"""Delegated subtasks and independent reviews, validated against the existing task graph."""

import hashlib
import json
from collections import Counter
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import agent_messages
import agent_runs
import capabilities
import contracts
import coordination
import planning
import tool_catalog
import usage
from access_control import protected
from agent_registry import Tag
from capabilities import Need

SCHEMA = """
alter table work_questions add column agent uuid;
alter table work_questions add column run uuid;
alter table work_questions add column details jsonb not null default '{}'::jsonb;
create table agent_delegations(
 room bigint not null, id uuid not null, run uuid not null, task text not null, agent uuid not null,
 mission_revision int not null, depth int not null, wait boolean not null, rationale text not null,
 body jsonb not null, state text not null
   check(state in ('pending','accepted','rejected','withdrawn')),
 reviewer text, created timestamptz not null default clock_timestamp(), primary key(room,id),
 foreign key(room,run) references agent_runs(room,id) on delete cascade,
 foreign key(room,task) references work_tasks(room,key) on delete cascade);
create table delegated_tasks(
 room bigint not null, task text not null, delegation uuid not null, primary key(room,task),
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,delegation) references agent_delegations(room,id) on delete cascade);
create table agent_reviews(
 room bigint not null, id uuid not null, subject_run uuid not null, author uuid not null,
 reviewer uuid not null check(reviewer<>author), requester text not null, task text not null,
 claim text not null, evidence jsonb not null, subject_digest text not null, review_run uuid,
 verdict text check(verdict in ('supports','disputes','inconclusive')),
 confidence text check(confidence in ('low','medium','high')), findings text,
 disagreements jsonb not null default '[]'::jsonb,
 resolution text check(resolution in ('upheld','overruled')), resolver text, note text,
 created timestamptz not null default clock_timestamp(), primary key(room,id), unique(room,task),
 foreign key(room,subject_run) references agent_runs(room,id) on delete cascade,
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,author) references agents(room,id) on delete cascade,
 foreign key(room,reviewer) references agents(room,id) on delete cascade);
"""
# What a reviewer was asked to check, and what it did about each point.
CHECKS = """
alter table agent_reviews add column requirements jsonb,add column checks jsonb,
 add column limitations text;
"""
QUESTIONS = """
create table agent_questions(
 room bigint not null, task text not null, run uuid not null, asker uuid not null,
 question bigint not null, answer bigint, answered timestamptz,
 created timestamptz not null default clock_timestamp(), primary key(room,task),
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,run) references agent_runs(room,id) on delete cascade,
 foreign key(room,asker) references agents(room,id) on delete cascade);
create index agent_question_run on agent_questions(room,run);
"""
MAX_QUESTIONS = 3
MAX_DEPTH = 2
OPEN_LIMIT = 12
Short = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"\S")]


class Subtask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: planning.TaskKey
    title: str = Field(max_length=200, pattern=r"\S")
    instructions: str = Field(max_length=4000, pattern=r"\S")
    criteria: str = Field(max_length=2000, pattern=r"\S")
    depends_on: list[planning.TaskKey] = Field(default_factory=list, max_length=8)
    capabilities: list[Tag] = Field(default_factory=list, max_length=12)
    technologies: list[Tag] = Field(default_factory=list, max_length=8)
    requires: list[Need] = Field(default_factory=list, max_length=12)
    assignee: UUID | None = None
    reviews: int = Field(default=0, ge=0, le=3)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accept", "reject"]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: UUID
    reviewer: UUID


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolution: Literal["upheld", "overruled"]
    note: Short


def normal(text):
    return " ".join(text.casefold().split())


def depth_of(db, room, task):
    row = db.execute(
        """select d.depth from delegated_tasks t join agent_delegations d
            on d.room=t.room and d.id=t.delegation where t.room=%s and t.task=%s""",
        (room, task),
    ).fetchone()
    return row[0] if row else 0


def validate(db, room, run, tasks):
    """Check every delegated task before anything is stored or dispatched."""
    if depth_of(db, room, run["task"]) >= MAX_DEPTH:
        raise HTTPException(422, "Delegated work cannot be delegated any further.")
    rows = planning.task_rows(db, room)
    parent = run["task"]
    drafts = [planning.Task.model_validate(item.model_dump()) for item in tasks]
    ordered = coordination.order_tasks(drafts, {row["key"] for row in rows})
    if any(parent in item.depends_on for item in ordered):
        raise HTTPException(422, "A delegated task cannot depend on its parent.")
    open_count = db.execute(
        """select count(*) from delegated_tasks d join work_tasks t on t.room=d.room and t.key=d.task
        where d.room=%s and t.status in ('waiting','running','blocked')""",
        (room,),
    ).fetchone()[0]
    if open_count + len(ordered) > OPEN_LIMIT:
        raise HTTPException(422, "The mission already has too much delegated work.")
    active = {
        (normal(row["title"]), normal(row["instructions"]))
        for row in rows
        if row["status"] not in ("completed", "cancelled")
    }
    mission = planning.mission(db, room)
    needed = 0
    for item in ordered:
        if (normal(item.title), normal(item.instructions)) in active:
            raise HTTPException(422, "A delegated task duplicates active work.")
        active.add((normal(item.title), normal(item.instructions)))
        row = db.execute(
            """select config from agents where room=%s and id=%s and shared and id<>%s
            and config->'permissions' ? 'task.execute'""",
            (room, item.assignee, run["agent"]),
        ).fetchone()
        if not row:
            raise HTTPException(422, "Delegate to another shared agent that can work.")
        if not agent_runs.match(row[0], item.model_dump(mode="json"), mission):
            raise HTTPException(422, "The chosen agent does not match the subtask.")
        needs = [need.model_dump() for need in item.requires]
        capabilities.check_known(needs)
        if reasons := capabilities.unmet(db, room, item.assignee, needs):
            raise HTTPException(422, "The chosen agent lacks: " + " ".join(reasons))
        if row[0]["provider"] not in ("deterministic", "external"):
            needed += row[0]["max_output_tokens"] + 1000
    if needed > usage.report(db, room)["remaining_tokens"]:
        raise HTTPException(422, "The token allowance cannot cover the subtasks.")
    return ordered


def choose(db, room, run, tasks):
    """Find an agent for each subtask that names none, and spread them."""
    import orchestration

    settings, given = run["settings"], Counter(item.assignee for item in tasks)
    team = {UUID(agent) for agent in settings.get("team", [])} or None
    for item in tasks:
        if item.assignee:
            continue
        options = [
            entry
            for entry in orchestration.recommendations(
                db,
                room,
                run["actor"],
                item.model_dump(mode="json"),
                team,
                settings["allow_provider"],
            )
            if entry["agent"] != run["agent"]
        ]
        if not options:
            raise HTTPException(422, f"No agent can take the subtask {item.key}.")
        best = min(options, key=lambda entry: given[entry["agent"]] // entry["slots"])
        item.assignee = best["agent"]
        given[best["agent"]] += 1
    return tasks


def propose(db, room, run, action):
    """Store a delegation. Automatic missions accept it. Other modes ask a coordinator."""
    tasks = choose(
        db, room, run, [Subtask.model_validate(item) for item in action.tasks]
    )
    validate(db, room, run, tasks)
    mission = planning.mission(db, room)
    did = uuid4()
    db.execute(
        """insert into agent_delegations(room,id,run,task,agent,mission_revision,depth,wait,
            rationale,body,state) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending')""",
        (
            room,
            did,
            run["id"],
            run["task"],
            run["agent"],
            mission["revision"],
            depth_of(db, room, run["task"]) + 1,
            action.wait,
            action.rationale,
            Jsonb([item.model_dump(mode="json") for item in tasks]),
        ),
    )
    author = f"agent:{run['agent']}"
    planning.event(
        db, room, run["task"], author, "agent.delegation.proposed", delegation=str(did)
    )
    if mission["mode"] == "automatic":
        accept(db, room, did, author, automatic=True)
        return did, "accepted"
    return did, "pending"


def depend(db, room, run, keys):
    """Make the parent wait for its subtasks through the ordinary dependency graph."""
    planning.check_dependencies(db, room, run["task"], keys)
    db.execute(
        "insert into work_dependencies(room,task,requires) select %s,%s,unnest(%s::text[])",
        (room, run["task"], keys),
    )
    db.execute(
        """update work_tasks set body=jsonb_set(body,'{depends_on}',body->'depends_on'||%s)
        where room=%s and key=%s""",
        (Jsonb(keys), room, run["task"]),
    )


def dispatch(db, room, run, key, agent):
    """Queue a subtask under the parent's own limits. Never use another owner's agent."""
    row = db.execute(
        "select config from agents where room=%s and id=%s and owner=%s",
        (room, agent, run["actor"]),
    ).fetchone()
    if not row:
        return None
    settings = run["settings"]
    outside = row[0]["provider"] == "external"
    limits = settings.get("external") or {"access": "write", "commands": False}
    small = packet(db, room, key) or question(db, room, key)
    if small:
        limits = {**limits, "access": "read", "commands": False}
    request = agent_runs.Start(
        key=f"team:{run['id']}:{key}"[:100],
        task=key,
        allow_provider=settings["allow_provider"],
        tools=set()
        if outside
        else {
            tool for tool in settings["tools"] if tool_catalog.approved(row[0], {tool})
        },
        external=agent_runs.External.model_validate(limits),
        publish_findings=settings["publish_findings"]
        and "knowledge.publish" in row[0]["permissions"],
        max_steps=settings["max_steps"],
        preference=settings["preference"],
    )
    try:
        with db.transaction():
            return agent_runs.create(
                db, room, run["actor"], request, team=settings.get("team")
            )["id"]
    except HTTPException as error:
        planning.event(
            db, room, key, run["actor"], "task.dispatch_failed", reason=error.detail
        )
        return None


def accept(db, room, did, actor, automatic=False):
    run_id, body, revision, wait = db.execute(
        """select run,body,mission_revision,wait from agent_delegations
        where room=%s and id=%s and state='pending'""",
        (room, did),
    ).fetchone()
    run = agent_runs.load(db, room, run_id)
    if run["state"] not in agent_runs.ACTIVE:
        raise HTTPException(409, "The run that proposed this delegation has ended.")
    if planning.mission(db, room)["revision"] != revision:
        raise HTTPException(409, "The objective changed after this proposal.")
    ordered = validate(db, room, run, [Subtask.model_validate(item) for item in body])
    for item in ordered:
        planning.save_task(db, room, run["actor"], item)
        db.execute(
            "insert into delegated_tasks(room,task,delegation) values(%s,%s,%s)",
            (room, item.key, did),
        )
    if wait:
        depend(db, room, run, [item.key for item in ordered])
    db.execute(
        "update agent_delegations set state='accepted',reviewer=%s where room=%s and id=%s",
        (actor, room, did),
    )
    planning.event(
        db, room, run["task"], actor, "agent.delegation.accepted", delegation=str(did)
    )
    if automatic or actor == run["actor"]:
        for item in ordered:
            dispatch(db, room, run, item.key, item.assignee)
    return run


def decide(db, room, did, actor, action):
    row = db.execute(
        "select run,state from agent_delegations where room=%s and id=%s", (room, did)
    ).fetchone()
    if not row:
        raise HTTPException(404)
    if row[1] != "pending":
        raise HTTPException(409, "This delegation has already been decided.")
    if action == "accept":
        run = accept(db, room, did, actor)
    else:
        run = agent_runs.load(db, room, row[0])
        db.execute(
            "update agent_delegations set state='rejected',reviewer=%s where room=%s and id=%s",
            (actor, room, did),
        )
        planning.event(
            db,
            room,
            run["task"],
            actor,
            "agent.delegation.rejected",
            delegation=str(did),
        )
    if run["state"] == "waiting_for_human" and run["checkpoint"].get(
        "delegation"
    ) == str(did):
        agent_runs.note(
            db,
            room,
            run,
            {"kind": "delegation_" + action + "ed", "author": actor, "id": str(did)},
        )
        agent_runs.set_task_state(db, room, run, "waiting")
        agent_runs.transition(db, room, run, "ready", reason="", delegation=None)


def authorized_team(db, room, run, agent):
    """Work for this agent may start without another decision by a person."""
    return planning.mission(db, room)["mode"] == "automatic" or str(agent) in run[
        "settings"
    ].get("team", [])


def question(db, room, task):
    row = db.execute(
        """select q.run,q.asker,a.name,q.question,r.task,q.answered is not null
        from agent_questions q join agents a on a.room=q.room and a.id=q.asker
        join agent_runs r on r.room=q.room and r.id=q.run where q.room=%s and q.task=%s""",
        (room, task),
    ).fetchone()
    names = ("run", "asker", "from", "message", "task", "answered")
    return dict(zip(names, row)) if row else None


def ask(db, room, run, responder, text):
    """Ask one teammate. The answer is a small task of its own, so nothing runs unseen."""
    if packet(db, room, run["task"]) or question(db, room, run["task"]):
        raise ValueError("Answer or review directly instead of asking another agent.")
    asked = db.execute(
        "select count(*) from agent_questions where room=%s and run=%s",
        (room, run["id"]),
    ).fetchone()[0]
    if asked >= MAX_QUESTIONS:
        raise ValueError("This run has already asked its limit of questions.")
    key = "answer-" + uuid4().hex[:16]
    subject = agent_runs.task(db, room, run["task"])
    planning.save_task(
        db,
        room,
        run["actor"],
        planning.Task(
            key=key,
            title=("Answer: " + text)[:200],
            instructions=(
                f"A teammate working on “{subject['title']}” asks: {text}\n"
                "Answer from what you know and from the supplied results. Say what is uncertain."
            ),
            criteria="A direct answer that lets the teammate continue.",
            assignee=responder,
        ),
    )
    sent = agent_messages.send(
        db,
        room,
        author=f"agent:{run['agent']}",
        owner=run["actor"],
        key=f"{run['id']}:{key}",
        body=agent_messages.Outgoing(text=text, to=[responder], kind="question"),
        sender=run["agent"],
        run=run["id"],
        task=run["task"],
    )
    db.execute(
        "insert into agent_questions(room,task,run,asker,question) values(%s,%s,%s,%s,%s)",
        (room, key, run["id"], run["agent"], sent["cursor"]),
    )
    depend(db, room, run, [key])
    if authorized_team(db, room, run, responder):
        dispatch(db, room, run, key, responder)
    return key


def answer(db, room, run, text, answered=True):
    """Return an answer to the agent that asked. Its task then continues."""
    asked = question(db, room, run["task"])
    if not asked or asked["answered"]:
        return False
    cursor = None
    try:
        with db.transaction():
            cursor = agent_messages.send(
                db,
                room,
                author=f"agent:{run['agent']}",
                owner=run["actor"],
                key=f"{run['id']}:answer",
                body=agent_messages.Outgoing(
                    text=text[:2000], to=[asked["asker"]], reply_to=asked["message"]
                ),
                sender=run["agent"],
                run=run["id"],
                task=run["task"],
            )["cursor"]
    except HTTPException:
        pass  # The answer still reaches the asker as the result of this task.
    db.execute(
        """update agent_questions set answer=%s,answered=clock_timestamp()
        where room=%s and task=%s""",
        (cursor, room, run["task"]),
    )
    agent_runs.set_task_state(
        db, room, run, "completed", text[:4000], accepted="system"
    )
    planning.event(
        db,
        room,
        run["task"],
        f"agent:{run['agent']}",
        "agent.question.answered" if answered else "agent.question.unanswered",
        asker=str(asked["asker"]),
        run=str(asked["run"]),
    )
    return True


def leave_waiting(db, room, run):
    """Close requests that a run no longer waits for."""
    db.execute(
        "update work_questions set superseded=true where room=%s and run=%s and answer is null",
        (room, run["id"]),
    )
    db.execute(
        """update agent_delegations set state='withdrawn' where room=%s and run=%s
        and state='pending' and wait""",
        (room, run["id"]),
    )


def digest(claim, evidence, delivered=None):
    """Names exactly what a review is about, with the files and code when there are some."""
    parts = [claim, evidence, *([delivered] if delivered else [])]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def delivery(submission):
    return {
        name: submission[name]
        for name in ("artifacts", "workspace")
        if submission.get(name)
    }


def submitted(submission):
    return digest(submission["summary"], submission["evidence"], delivery(submission))


def worked_before(db, room, run):
    """Agents that had this task earlier. They would review their own work."""
    return {
        agent
        for (agent,) in db.execute(
            "select distinct agent from agent_runs where room=%s and task=%s and step_count>0",
            (room, run["task"]),
        )
    } | {run["agent"]}


def request_review(db, room, run, reviewer, claim, evidence, requester, delivered=None):
    row = db.execute(
        """select config,owner from agents where room=%s and id=%s and shared and id<>%s
        and config->'permissions' ? 'task.execute' and config->'permissions' ? 'task.review'""",
        (room, reviewer, run["agent"]),
    ).fetchone()
    if not row:
        raise HTTPException(422, "Choose another shared agent allowed to review work.")
    if reviewer in worked_before(db, room, run):
        raise HTTPException(
            422, "This agent worked on the task before. Choose one that did not."
        )
    if (
        db.execute(
            "select count(*) from agent_reviews where room=%s and subject_run=%s",
            (room, run["id"]),
        ).fetchone()[0]
        >= 6
    ):
        raise HTTPException(409, "This run already has six reviews.")
    rid = uuid4()
    key = "review-" + rid.hex[:16]
    subject = agent_runs.task(db, room, run["task"])
    planning.save_task(
        db,
        room,
        run["actor"],
        planning.Task(
            key=key,
            title=("Review: " + subject["title"])[:200],
            instructions="Check the result in the review packet yourself, one requirement after "
            "the other. The claim is what the author says about it and proves nothing.",
            criteria="Record a verdict, what you checked for each requirement and how, your "
            "confidence and what you could not check.",
            assignee=reviewer,
        ),
    )
    db.execute(
        """insert into agent_reviews(room,id,subject_run,author,reviewer,requester,task,claim,
            evidence,subject_digest,requirements) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            rid,
            run["id"],
            run["agent"],
            reviewer,
            requester,
            key,
            claim,
            Jsonb(evidence),
            digest(claim, evidence, delivered),
            Jsonb(contracts.to_judge(subject)),
        ),
    )
    planning.event(
        db,
        room,
        run["task"],
        requester,
        "agent.review.requested",
        review=str(rid),
        reviewer=str(reviewer),
    )
    return rid, key


def packet(db, room, task):
    row = db.execute(
        """select v.id,v.claim,v.evidence,a.name,s.task,v.requirements,
            t.body->>'title',t.body->>'instructions'
        from agent_reviews v join agents a on a.room=v.room and a.id=v.author
        join agent_runs s on s.room=v.room and s.id=v.subject_run
        join work_tasks t on t.room=v.room and t.key=s.task
        where v.room=%s and v.task=%s""",
        (room, task),
    ).fetchone()
    if not row:
        return None
    # What was asked comes first, and what the author says about it last.
    changes = db.execute(
        """select c.repository,c.branch,c.files,c.diff from task_changes c
        join agent_reviews v on v.room=c.room and v.subject_run=c.run
        where v.room=%s and v.task=%s""",
        (room, task),
    ).fetchone()
    made = (
        {"code_changes": dict(zip(("repository", "branch", "files"), changes[:3]))}
        if changes
        else {}
    )
    if changes:
        made["code_changes"]["diff"] = changes[3][:30_000]
    return {
        **made,
        "id": str(row[0]),
        "task": row[4],
        "original": {"title": row[6], "instructions": row[7]},
        "requirements": row[5] or [],
        "author": row[3],
        "claim": row[1],
        "evidence": row[2],
    }


def explicit(review):
    """A reviewer who supports a result must have checked something and found no problem."""
    if review["checks"] is None:
        return True  # From before reviewers were asked for this.
    results = {
        item["result"]
        for item in review["checks"]
        if item["result"] != "met" or item["how"].strip()
    }
    return "met" in results and "not_met" not in results


def record_verdict(db, room, run, action):
    asked = db.execute(
        "select requirements from agent_reviews where room=%s and task=%s",
        (room, run["task"]),
    ).fetchone()
    known = {item["id"] for item in (asked and asked[0]) or []}
    # The first answer to each requirement counts, and nobody can add requirements.
    checks = {
        item.id: item.model_dump()
        for item in reversed(action.checks)
        if item.id in known
    }
    review = db.execute(
        """update agent_reviews set review_run=%s,verdict=%s,confidence=%s,findings=%s,disagreements=%s,
        checks=%s,limitations=%s
        where room=%s and task=%s and reviewer=%s and verdict is null returning id,subject_run""",
        (
            run["id"],
            action.verdict,
            action.confidence,
            action.findings,
            Jsonb(action.disagreements),
            Jsonb([checks[key] for key in sorted(checks)]),
            action.limitations,
            room,
            run["task"],
            run["agent"],
        ),
    ).fetchone()
    if not review:
        raise ValueError("This run has no open review.")
    agent_runs.set_task_state(
        db,
        room,
        run,
        "completed",
        f"{action.verdict}: {action.findings}",
        accepted="system",
    )
    agent_runs.transition(db, room, run, "completed", review=str(review[0]))
    planning.event(
        db,
        room,
        run["task"],
        f"agent:{run['agent']}",
        "agent.review.submitted",
        review=str(review[0]),
        verdict=action.verdict,
        confidence=action.confidence,
        checked=sum(item["result"] != "not_checked" for item in checks.values()),
        requirements=len(known),
    )


def reviews(db, room, run=None):
    found = [
        {
            "id": row[0],
            "run": row[1],
            "author": row[2],
            "reviewer": row[3],
            "requester": row[4],
            "task": row[5],
            "claim": row[6],
            "evidence": row[7],
            "verdict": row[8],
            "confidence": row[9],
            "findings": row[10],
            "disagreements": row[11],
            "resolution": row[12],
            "resolver": row[13],
            "note": row[14],
            "same_owner": row[15],
            "current": row[16] is None
            or row[4].startswith("agent:")
            # Reviews from before M58 name the text only.
            or row[17]
            in (submitted(row[16]), digest(row[16]["summary"], row[16]["evidence"])),
            "exact": bool(row[16]) and row[17] == submitted(row[16]),
            "checks": row[18],
            "limitations": row[19],
            "requirements": row[20] or [],
            "other_model": row[21],
        }
        for row in db.execute(
            """select v.id,v.subject_run,v.author,v.reviewer,v.requester,v.task,v.claim,v.evidence,
                v.verdict,v.confidence,v.findings,v.disagreements,v.resolution,v.resolver,v.note,
                a.owner=b.owner,r.checkpoint->'submission',v.subject_digest,
                v.checks,v.limitations,v.requirements,
                (a.config->>'provider',a.config->>'tool',a.config->>'model') is distinct from
                (b.config->>'provider',b.config->>'tool',b.config->>'model')
            from agent_reviews v join agent_runs r on r.room=v.room and r.id=v.subject_run
            join agents a on a.room=v.room and a.id=v.author
            join agents b on b.room=v.room and b.id=v.reviewer
            where v.room=%s and (%s::uuid is null or v.subject_run=%s)
            order by v.created desc,v.id limit 100""",
            (room, run, run),
        )
    ]
    return [
        {**item, "explicit": bool(item["verdict"]) and explicit(item)} for item in found
    ]


def supporters(found, other_model=False):
    """Different agents that checked exactly what was submitted, and support it."""
    return {
        item["reviewer"]
        for item in found
        if item["exact"]
        and (item["other_model"] or not other_model)
        and (
            (item["verdict"] == "supports" and item["explicit"])
            or item["resolution"] == "overruled"
        )
    }


def contradicts(review):
    """The verdict supports the result, and the same reviewer found a requirement not met."""
    return any(item["result"] == "not_met" for item in review["checks"] or [])


def request_required(db, room, run):
    """Ask for the reviews that the task needs. Prefer a reviewer with another model."""
    import orchestration

    item = agent_runs.task(db, room, run["task"])
    needed = item.get("reviews") or 0
    if not needed or packet(db, room, run["task"]):
        return
    found = [entry for entry in reviews(db, room, run["id"]) if entry["exact"]]
    asked = {entry["reviewer"] for entry in found}
    before = worked_before(db, room, run)
    submission = run["checkpoint"]["submission"]
    options = orchestration.recommendations(
        db,
        room,
        run["actor"],
        {"key": item["key"], "capabilities": [], "languages": []},
        allow_provider=run["settings"]["allow_provider"],
        goal="quality",
    )
    models = dict(
        db.execute(
            """select id,concat(config->>'provider','/',coalesce(config->>'tool',''),'/',
              config->>'model') from agents where room=%s""",
            (room,),
        ).fetchall()
    )
    options = [
        entry
        for entry in options
        if entry["agent"] not in asked | before
        and "task.review" in entry["permissions"]
        and authorized_team(db, room, run, entry["agent"])
    ]
    if (item.get("contract") or {}).get("other_model"):
        options = [
            entry for entry in options if models[entry["agent"]] != models[run["agent"]]
        ]
    options.sort(key=lambda entry: models[entry["agent"]] == models[run["agent"]])
    for entry in options[: max(0, needed - len(asked))]:
        try:
            with db.transaction():
                _, key = request_review(
                    db,
                    room,
                    run,
                    entry["agent"],
                    submission["summary"],
                    submission["evidence"],
                    "system",
                    delivery(submission),
                )
        except HTTPException:
            break
        dispatch(db, room, run, key, entry["agent"])
        asked.add(entry["agent"])
    if len(asked) < needed:
        planning.event(
            db,
            room,
            run["task"],
            "system",
            "agent.review.missing",
            run=str(run["id"]),
            needed=needed,
            asked=len(asked),
        )


def check_acceptance(db, room, run, actor, body):
    """A person must settle open disagreement before accepting the work."""
    found = reviews(db, room, run["id"])
    item = agent_runs.task(db, room, run["task"])
    needed = item.get("reviews") or 0
    other = bool((item.get("contract") or {}).get("other_model"))
    support = len(supporters(found, other))
    waiting = any(item["current"] and not item["verdict"] for item in found)
    if support < needed or (waiting and body.without_reviews):
        if not body.without_reviews:
            raise HTTPException(
                409,
                f"This task needs {needed} independent reviews that checked this exact "
                f"result{' with another tool or model' if other else ''} and support it. "
                f"It has {support}.",
            )
        if not body.message.strip():
            raise HTTPException(422, "Say why you accept it without the reviews.")
        planning.event(
            db,
            room,
            run["task"],
            actor,
            "agent.review.waived",
            run=str(run["id"]),
            reason=body.message,
            needed=needed,
            support=support,
        )
    for review in found:
        if (
            review["current"]
            and not review["resolution"]
            and (review["verdict"] != "supports" or contradicts(review))
            # Not waiting for a verdict is the person's choice. Ignoring one is not.
            and (review["verdict"] or not body.without_reviews)
        ):
            raise HTTPException(
                409, "Resolve the open or disputed review before accepting this work."
            )


def routes(access):
    router = APIRouter(prefix="/runtime")

    @router.get("/delegations")
    def delegations(
        authorization: str = Header(), limit: int = Query(default=50, ge=1, le=100)
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            agent_messages.people_only(db, room, actor)
            return [
                dict(
                    zip(
                        (
                            "id",
                            "run",
                            "task",
                            "agent",
                            "wait",
                            "rationale",
                            "tasks",
                            "state",
                            "reviewer",
                            "created",
                        ),
                        row,
                    )
                )
                for row in db.execute(
                    """select id,run,task,agent,wait,rationale,body,state,reviewer,created
                    from agent_delegations where room=%s order by created desc,id limit %s""",
                    (room, limit),
                )
            ]

    @router.post("/delegations/{did}")
    def review_delegation(did: UUID, body: Decision, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            decide(db, room, did, actor, body.action)
            return {"state": body.action + "ed"}

    @router.get("/reviews")
    def list_reviews(run: UUID | None = None, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            agent_messages.people_only(db, room, actor)
            return reviews(db, room, run)

    @router.post("/reviews", status_code=201)
    def ask_review(body: ReviewRequest, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            run = agent_runs.load(db, room, body.run)
            submission = run["checkpoint"].get("submission")
            if run["state"] != "verifying" or not submission:
                raise HTTPException(409, "Only a submitted result can be reviewed.")
            rid, key = request_review(
                db,
                room,
                run,
                body.reviewer,
                submission["summary"],
                submission["evidence"],
                actor,
                delivery(submission),
            )
            queued = (
                dispatch(db, room, run, key, body.reviewer)
                if actor == run["actor"]
                else None
            )
            return {"id": rid, "task": key, "run": queued}

    @router.post("/reviews/{rid}/resolve")
    def resolve(rid: UUID, body: Resolution, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            row = db.execute(
                """update agent_reviews set resolution=%s,resolver=%s,note=%s
                where room=%s and id=%s and verdict is not null and resolution is null returning task""",
                (body.resolution, actor, body.note, room, rid),
            ).fetchone()
            if not row:
                raise HTTPException(409, "This review has no open verdict.")
            planning.event(
                db, room, row[0], actor, "agent.review.resolved", review=str(rid)
            )
            return {"resolution": body.resolution}

    return router
