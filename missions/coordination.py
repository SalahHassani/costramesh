"""Structured agent proposals, mission responsibilities and clarification."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from agents import capabilities, scheduling
from core import hooks, languages
from core.work_records import event, member_is_human
from missions import planning
from security import leaks
from security.access_control import protected

SCHEMA = """
create table mission_roles(
 room bigint not null references primary_missions on delete cascade, agent uuid not null,
 role text not null, instructions text not null, revision int not null default 1,
 primary key(room,agent), foreign key(room,agent) references agents on delete cascade);
create table plan_proposals(
 room bigint not null references primary_missions on delete cascade, id uuid not null,
 actor text not null, nonce text not null, mission_revision int not null, body jsonb not null,
 state text not null, reviewer text, created timestamptz not null default now(),
 primary key(room,id), unique(room,actor,nonce));
create table work_questions(
 room bigint not null, id uuid not null, task text not null, actor text not null,
 question text not null, answer text, reviewer text, superseded boolean not null default false, created timestamptz not null default now(),
 primary key(room,id), foreign key(room,task) references work_tasks on delete cascade);
create unique index work_unanswered_question on work_questions(room,task) where answer is null and not superseded;
"""
# What a planner asked or assumed about one revision of the goal, before it planned.
GOAL_CHECKS = """
create table if not exists goal_checks(
 room bigint not null references primary_missions on delete cascade,
 mission_revision int not null, actor text not null, questions jsonb not null,
 assumptions jsonb not null, answers jsonb, state text not null, reviewer text,
 created timestamptz not null default now(), primary key(room,mission_revision));
"""


class Role(BaseModel):
    role: str = Field(max_length=80, pattern=r"\S")
    instructions: str = Field(default="", max_length=4000)
    revision: int = Field(default=0, ge=0)


class Proposal(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    rationale: str = Field(max_length=4000, pattern=r"\S")
    tasks: list[planning.Task] = Field(min_length=1, max_length=12)


class Review(BaseModel):
    action: Literal["accept", "reject"]


class Question(BaseModel):
    lease: UUID
    question: str = Field(max_length=4000, pattern=r"\S")


class Answer(BaseModel):
    answer: str = Field(max_length=4000, pattern=r"\S")


Line = Annotated[str, Field(max_length=500, pattern=r"\S")]


class GoalCheck(BaseModel):
    questions: list[Line] = Field(default_factory=list, max_length=3)
    assumptions: list[Line] = Field(default_factory=list, max_length=8)


class GoalAnswer(BaseModel):
    answers: list[Annotated[str, Field(max_length=2000)]] = Field(
        default_factory=list, max_length=3
    )
    assume: bool = False


def goal_checks(db, room):
    """Newest first: what was asked or assumed about the goal, and what came back."""
    return [
        {
            "mission_revision": revision,
            "author": actor,
            "questions": questions,
            "assumptions": assumptions,
            "answers": answers,
            "state": state,
        }
        for revision, actor, questions, assumptions, answers, state in db.execute(
            """select mission_revision,actor,questions,assumptions,answers,state
            from goal_checks where room=%s order by mission_revision desc limit 5""",
            (room,),
        )
    ]


def clarified(db, room):
    """The settled part, as lines that go to agents with the goal."""
    lines = []
    for check in reversed(goal_checks(db, room)):
        if check["state"] == "answered":
            lines += [
                f"Asked: {q} Answered: {a}"
                for q, a in zip(check["questions"], check["answers"], strict=True)
                if a.strip()
            ]
        if check["state"] != "waiting":
            lines += [f"Assumed: {text}" for text in check["assumptions"]]
    return lines


def planner(db, room, actor):
    """The current goal, for a person or an agent that may plan."""
    current = planning.mission(db, room)
    if not current:
        raise HTTPException(409, "Create the mission first.")
    human = member_is_human(db, room, actor)
    if (
        not human
        and not shared_worker(db, room, actor, "task.plan")
        and not asked(db, room, actor, current["revision"])
    ):
        raise HTTPException(403)
    return current, human


def asked(db, room, actor, revision):
    """A person pressed "Plan the work" for this agent and this version of the goal.
    That lets it plan this goal, and gives it no lasting right."""
    return db.execute(
        """select 1 from work_events e join agents a on a.room=e.room
        and a.id::text=e.payload->>'agent'
        where e.room=%s and e.kind='plan.requested' and a.worker=%s and a.shared
          and not a.paused and e.payload->>'revision'=%s""",
        (room, actor, str(revision)),
    ).fetchone()


def shared_worker(db, room, actor, permission):
    return db.execute(
        """select id from agents where room=%s and worker=%s and shared
        and config->'permissions' ? %s""",
        (room, actor, permission),
    ).fetchone()


def save_role(db, room, actor, agent, body):
    if (
        not planning.mission(db, room)
        or not db.execute(
            "select 1 from agents where room=%s and id=%s and shared",
            (room, agent),
        ).fetchone()
    ):
        raise HTTPException(404)
    current = db.execute(
        "select revision from mission_roles where room=%s and agent=%s",
        (room, agent),
    ).fetchone()
    if (current[0] if current else 0) != body.revision:
        raise HTTPException(409, "Reload the current responsibility.")
    revision = body.revision + 1
    db.execute(
        """insert into mission_roles values(%s,%s,%s,%s,%s)
        on conflict(room,agent) do update set role=excluded.role,
        instructions=excluded.instructions,revision=excluded.revision""",
        (room, agent, body.role, body.instructions, revision),
    )
    event(
        db,
        room,
        None,
        actor,
        "agent.role_changed",
        agent=str(agent),
        revision=revision,
    )
    return {"revision": revision}


def order_tasks(tasks, existing):
    items = {task.key: task for task in tasks}
    if (
        len(items) != len(tasks)
        or any(task.revision for task in tasks)
        or items.keys() & existing
    ):
        raise HTTPException(422, "Proposals must contain unique new task keys.")
    if any(set(task.depends_on) - (items.keys() | existing) for task in tasks):
        raise HTTPException(422, "The proposal references a missing dependency.")
    ordered = []
    while items:
        ready = [
            task for task in items.values() if not items.keys() & set(task.depends_on)
        ]
        if not ready:
            raise HTTPException(422, "The proposal contains a dependency cycle.")
        for task in ready:
            ordered.append(task)
            del items[task.key]
    return ordered


# Seconds without a sign of life after which an agent is not counted as there.
ALIVE = 60


def able(db, room, task, lost=None):
    """Agents that may take this task: rights and skills first."""
    primary = planning.mission(db, room) or {}
    wanted = [
        task.get(name) or primary.get(name)
        for name in ("source_language", "working_language", "output_language")
    ]
    skills = [*task.get("capabilities", []), *task.get("technologies", [])]
    return [
        (str(aid), name, config, bool(online))
        for aid, name, worker, config, online in db.execute(
            """select a.id,a.name,a.worker,a.config,
            a.heartbeat>clock_timestamp()-%s*interval '1 second'
            from agents a where a.room=%s and a.shared and not a.paused
              and a.config->'permissions' ? 'task.execute'
              and (a.config->>'provider'<>'external' or a.worker is not null)
            order by a.name,a.id""",
            (ALIVE, room),
        )
        if str(aid) != lost
        and (lost is None or worker != lost)
        and languages.technologies(config["capabilities"], skills)
        and languages.supports(config["languages"], wanted)
        and not capabilities.unmet(db, room, aid, task.get("requires"))
    ]


def reviews(role):
    return "review" in role.lower()


def earlier(tasks, key):
    """The keys of every step that this task stands on."""
    items = {task["key"]: task for task in tasks}
    found: set[str] = set()
    waiting = list(items[key]["depends_on"])
    while waiting:
        before = waiting.pop()
        if before in items and before not in found:
            found.add(before)
            waiting += items[before]["depends_on"]
    return found


def builders(tasks, key):
    """Who has built what this task stands on."""
    steps = earlier(tasks, key)
    return {
        task["assignee"] or task.get("person")
        for task in tasks
        if task["key"] in steps and not reviews(task.get("role", ""))
    } - {None, ""}


@hooks.provides("team_changed")
def share_out(db, room, lost=None):
    """Give every task that has a role and has not started to an agent, or say why not.
    What a person chose stays. "lost" is an agent, or its worker, that went silent."""
    tasks = planning.task_rows(db, room)
    movable = [
        task
        for task in tasks
        if task.get("role")
        and task["status"] in ("waiting", "blocked")
        and not task["attempts"]
        and not task.get("person")
        and (not task["assignee"] or task.get("auto"))
    ]
    if not movable:
        return
    history = scheduling.history(db, room)
    roles = dict(
        db.execute(
            "select agent::text,lower(role) from mission_roles where room=%s", (room,)
        )
    )
    keys = {task["key"] for task in movable}
    load: dict[str, int] = {}
    for task in tasks:
        if (
            task["key"] not in keys
            and task["assignee"]
            and task["status"] not in ("completed", "cancelled", "failed")
        ):
            load[task["assignee"]] = load.get(task["assignee"], 0) + 1
    before = {task["key"]: task["assignee"] for task in movable}
    # Reviews first: whoever reviews a step is then kept from building it.
    ordered = sorted(movable, key=lambda task: not reviews(task["role"]))
    reviewers = {
        task["assignee"] or task.get("person")
        for task in tasks
        if reviews(task.get("role", "")) and task["key"] not in keys
    }
    for task in movable:
        task["assignee"] = task["assignee"] if task["key"] not in keys else None
    for task in ordered:
        found = able(db, room, task, lost)
        if reviews(task["role"]):
            apart = builders(tasks, task["key"])
        else:
            apart = {
                review["assignee"] or review.get("person")
                for review in tasks
                if reviews(review.get("role", ""))
                and task["key"] in earlier(tasks, review["key"])
            }
        found = [item for item in found if item[0] not in apart] or found
        best = None
        if found:
            ranked = scheduling.rank(
                [
                    {
                        "agent": aid,
                        "online": online,
                        "active_runs": load.get(aid, 0),
                        "slots": 1,
                        "completed_runs": 0,
                    }
                    for aid, _name, _config, online in found
                ],
                task,
                history,
            )
            role = task["role"].lower()
            fits = {
                aid
                for aid, _name, config, _online in found
                if roles.get(aid) == role
                or role in (c.lower() for c in config["capabilities"])
            }
            ranked.sort(
                key=lambda item: (
                    item["agent"] not in fits,
                    # The same few review, so that the others stay free to build.
                    reviews(task["role"]) and item["agent"] not in reviewers,
                )
            )
            best = ranked[0]["agent"]
            load[best] = load.get(best, 0) + 1
            if reviews(task["role"]):
                reviewers.add(best)
        if best == before[task["key"]]:
            continue
        task["assignee"] = best
        db.execute(
            """update work_tasks set revision=revision+1,
            body=body||jsonb_build_object('assignee',%s::text,'auto',true)
            where room=%s and key=%s""",
            (best, room, task["key"]),
        )
        name = next((n for aid, n, _c, _o in found if aid == best), None)
        event(
            db,
            room,
            task["key"],
            "system",
            "task.assigned",
            agent=name,
            reason="The agent went silent." if lost else "The team was shared out.",
        )


def team(db, room):
    """The plan as people read it: each task, its role and who has it."""
    names = dict(db.execute("select id::text,name from agents where room=%s", (room,)))
    tasks = planning.task_rows(db, room)
    planned = [task for task in tasks if task.get("role")]
    notes = []
    for task in planned:
        holder = task["assignee"] or task.get("person")
        if not holder and task["status"] != "cancelled":
            notes.append(f"Nobody here can do “{task['title']}” yet.")
        if reviews(task["role"]) and holder in builders(tasks, task["key"]):
            notes.append("No independent review: your own check is the only one.")
    if planned and not any(reviews(task["role"]) for task in planned):
        notes.append("The plan has no review step: your own check is the only one.")
    return {
        "mode": (planning.mission(db, room) or {}).get("mode"),
        "notes": list(dict.fromkeys(notes)),
        "tasks": [
            {
                "key": task["key"],
                "title": task["title"],
                "role": task["role"],
                "status": task["status"],
                "agent": task["assignee"],
                "name": names.get(task["assignee"]) or task.get("person") or None,
            }
            for task in planned
        ],
    }


class Start(BaseModel):
    start: Literal["ask", "self"] = "ask"


class Move(BaseModel):
    agent: UUID | None = None
    person: str = Field(default="", max_length=32)


def accept_tasks(db, room, actor, tasks):
    existing = {
        key
        for (key,) in db.execute("select key from work_tasks where room=%s", (room,))
    }
    automatic = (planning.mission(db, room) or {}).get("mode") == "automatic"
    for task in order_tasks(tasks, existing):
        # A team that starts by itself goes on from finished steps. A person still
        # accepts the results.
        if automatic and task.role:
            task = task.model_copy(update={"inputs": "provisional"})
        planning.save_task(db, room, actor, task)
    share_out(db, room)


def routes(access):
    router = APIRouter(prefix="/plan")

    @router.get("/roles")
    def roles(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            return [
                {
                    "agent": agent,
                    "role": role,
                    "instructions": instructions,
                    "revision": revision,
                }
                for agent, role, instructions, revision in db.execute(
                    """select m.agent,m.role,m.instructions,m.revision
                    from mission_roles m join agents g on g.room=m.room and g.id=m.agent
                    where m.room=%s and (g.shared or g.owner=%s or g.worker=%s) order by g.name,g.id""",
                    (room, actor, actor),
                )
            ]

    @router.put("/roles/{agent}")
    def set_role(agent: UUID, body: Role, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return save_role(db, room, actor, agent, body)

    @router.get("/proposals")
    def inbox(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return [
                {
                    "id": eid,
                    "author": actor,
                    "state": state,
                    "mission_revision": revision,
                    **body,
                }
                for eid, actor, state, revision, body in db.execute(
                    """select id,actor,state,mission_revision,body from plan_proposals
                    where room=%s order by created desc,id limit 100""",
                    (room,),
                )
            ]

    @router.post("/proposals")
    def propose(body: Proposal, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            current, human = planner(db, room, actor)
            previous = db.execute(
                "select id,state from plan_proposals where room=%s and actor=%s and nonce=%s",
                (room, actor, body.key),
            ).fetchone()
            if previous:
                return {"id": previous[0], "state": previous[1]}
            if not human and any(
                check["state"] == "waiting"
                and check["mission_revision"] == current["revision"]
                for check in goal_checks(db, room)
            ):
                raise HTTPException(
                    409, "Wait for a person to answer the questions about the goal."
                )
            automatic = not human and current["mode"] == "automatic"
            if automatic:
                accept_tasks(db, room, actor, body.tasks)
            state = "accepted" if automatic else "pending"
            eid = uuid4()
            db.execute(
                """insert into plan_proposals(room,id,actor,nonce,mission_revision,body,state)
                values(%s,%s,%s,%s,%s,%s,%s)""",
                (
                    room,
                    eid,
                    actor,
                    body.key,
                    current["revision"],
                    Jsonb(body.model_dump(mode="json", exclude={"key"})),
                    state,
                ),
            )
            event(
                db, room, None, actor, "plan.proposed", proposal=str(eid), state=state
            )
            return {"id": eid, "state": state}

    @router.post("/proposals/{proposal}")
    def review(proposal: UUID, body: Review, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            row = db.execute(
                "select state,mission_revision,body from plan_proposals where room=%s and id=%s",
                (room, proposal),
            ).fetchone()
            if not row:
                raise HTTPException(404)
            state, revision, content = row
            if state != "pending":
                raise HTTPException(409, "This proposal has already been reviewed.")
            if body.action == "accept":
                current = planning.mission(db, room)
                if current is None or current["revision"] != revision:
                    raise HTTPException(
                        409, "The proposal describes a previous objective revision."
                    )
                accept_tasks(
                    db,
                    room,
                    actor,
                    [planning.Task.model_validate(item) for item in content["tasks"]],
                )
            state = "accepted" if body.action == "accept" else "rejected"
            db.execute(
                "update plan_proposals set state=%s,reviewer=%s where room=%s and id=%s",
                (state, actor, room, proposal),
            )
            event(db, room, None, actor, "plan." + state, proposal=str(proposal))
            return {"state": state}

    @router.post("/work")
    def work(body: Start, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            current = planning.mission(db, room)
            if not current:
                raise HTTPException(409, "Say what you want to get done first.")
            mode = "automatic" if body.start == "self" else "hybrid"
            if current["mode"] != mode:
                kept = {
                    k: v
                    for k, v in current.items()
                    if k in planning.Mission.model_fields
                }
                kept["mode"] = mode
                current = planning.save_mission(
                    db, room, actor, planning.Mission(**kept)
                )
            found = db.execute(
                """select a.id,a.name,a.config->>'provider',a.worker from agents a
                where a.room=%s and a.shared and not a.paused
                  and (a.config->'permissions' ? 'task.plan'
                    or a.config->>'provider'='external'
                      and a.config->'permissions' ? 'task.execute')
                  and (a.config->>'provider'<>'external' or a.worker is not null)
                order by not a.config->'permissions' ? 'task.plan',
                  a.config->>'provider'<>'external',a.name""",
                (room,),
            ).fetchone()
            if not found:
                # An assistant that joined by address has no profile. It suggests tasks.
                there = db.execute(
                    """select name from mcp_seen join assignments a using(room,name)
                    where room=%s and not a.human and a.role<>'observer'
                    order by seen desc,name limit 1""",
                    (room,),
                ).fetchone()
                if there:
                    return {
                        "mode": mode,
                        "planner": there[0],
                        "message": f"@{there[0]} please plan the work for the goal: "
                        "read it, ask_about_goal if something is unclear, agree with the "
                        "others who does what, then suggest_tasks with a role and a doer "
                        "each.",
                        "note": "If it does not answer, tell it in its own window to "
                        "read the messages here.",
                    }
                raise HTTPException(
                    409, "Add an agent or an assistant first, then plan the work."
                )
            aid, name, provider, worker = found
            event(
                db,
                room,
                None,
                actor,
                "plan.requested",
                planner=name,
                agent=str(aid),
                revision=current["revision"],
            )
            if provider != "external":
                return {"mode": mode, "native": str(aid), "planner": name}
            return {
                "mode": mode,
                "planner": name,
                "message": f"@{worker} please plan the work for the goal: read it, "
                "ask_about_goal, then propose tasks with a role each (for example "
                "research, design, build, test, review).",
            }

    @router.get("/team")
    def plan_team(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return team(db, room)

    @router.post("/tasks/{task}/move")
    def move(task: planning.TaskKey, body: Move, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            if body.person and not member_is_human(db, room, body.person):
                raise HTTPException(422, "Choose a person of this sandbox.")
            if body.agent and body.person:
                raise HTTPException(422, "Choose an agent or a person.")
            if (
                body.agent
                and not db.execute(
                    """select 1 from agents where room=%s and id=%s and shared
                and config->'permissions' ? 'task.execute'""",
                    (room, body.agent),
                ).fetchone()
            ):
                raise HTTPException(422, "Choose a shared agent that runs tasks.")
            if not db.execute(
                """update work_tasks set revision=revision+1,body=body||
                jsonb_build_object('assignee',%s::text,'person',%s::text,'auto',false)
                where room=%s and key=%s and status in ('waiting','blocked')
                returning key""",
                (
                    str(body.agent) if body.agent else None,
                    body.person,
                    room,
                    task,
                ),
            ).fetchone():
                raise HTTPException(409, "Only a task that is not running can move.")
            event(db, room, task, actor, "task.moved")
            return team(db, room)

    @router.get("/goal-check")
    def checks(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return goal_checks(db, room)

    @router.post("/goal-check")
    def check(body: GoalCheck, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            # Every working member may ask. Only who may plan can go on to a plan.
            current = planning.mission(db, room)
            if not current:
                raise HTTPException(409, "Create the mission first.")
            if not body.questions and not body.assumptions:
                raise HTTPException(422, "Give questions or assumptions.")
            for line in (*body.questions, *body.assumptions):
                leaks.guard(db, room, line)
            state = "waiting" if body.questions else "noted"
            if not db.execute(
                """insert into goal_checks(room,mission_revision,actor,questions,
                assumptions,state) values(%s,%s,%s,%s,%s,%s) on conflict do nothing
                returning state""",
                (
                    room,
                    current["revision"],
                    actor,
                    Jsonb(body.questions),
                    Jsonb(body.assumptions),
                    state,
                ),
            ).fetchone():
                raise HTTPException(
                    409, "This version of the goal was already checked."
                )
            event(db, room, None, actor, "goal.checked", state=state)
            return {"mission_revision": current["revision"], "state": state}

    @router.post("/goal-check/{revision}")
    def settle(revision: int, body: GoalAnswer, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            row = db.execute(
                """select questions from goal_checks where room=%s
                and mission_revision=%s and state='waiting' for update""",
                (room, revision),
            ).fetchone()
            if not row:
                raise HTTPException(409, "No question is waiting.")
            answers, state = None, "assumed"
            if not body.assume:
                if len(body.answers) != len(row[0]) or not any(
                    a.strip() for a in body.answers
                ):
                    raise HTTPException(422, "Answer the questions, or go on.")
                for line in body.answers:
                    leaks.guard(db, room, line)
                answers, state = Jsonb(body.answers), "answered"
            db.execute(
                """update goal_checks set answers=%s,state=%s,reviewer=%s
                where room=%s and mission_revision=%s""",
                (answers, state, actor, room, revision),
            )
            event(db, room, None, actor, "goal." + state)
            return {"state": state}

    @router.get("/questions")
    def questions(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return [
                {
                    "id": eid,
                    "task": task,
                    "author": actor,
                    "question": question,
                    "answer": answer,
                    "superseded": superseded,
                    "agent": agent,
                    "run": run,
                    **details,
                }
                for eid, task, actor, question, answer, superseded, agent, run, details in db.execute(
                    """select id,task,actor,question,answer,superseded,agent,run,details from work_questions
                    where room=%s order by created desc,id limit 100""",
                    (room,),
                )
            ]

    @router.post("/tasks/{task}/question")
    def ask(task: planning.TaskKey, body: Question, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            if not member_is_human(db, room, actor) and not planning.worker_profile(
                db, room, actor
            ):
                raise HTTPException(403)
            if not db.execute(
                """delete from work_leases where room=%s and task=%s and actor=%s and token=%s
                and expires>clock_timestamp() returning task""",
                (room, task, actor, body.lease),
            ).fetchone():
                raise HTTPException(409, "This task lease is no longer active.")
            eid = uuid4()
            db.execute(
                """insert into work_questions(room,id,task,actor,question) values(%s,%s,%s,%s,%s)""",
                (room, eid, task, actor, body.question),
            )
            db.execute(
                "update work_tasks set status='blocked',revision=revision+1 where room=%s and key=%s",
                (room, task),
            )
            event(db, room, task, actor, "task.question", question=str(eid))
            return {"id": eid, "status": "blocked"}

    @router.post("/questions/{question}")
    def answer(question: UUID, body: Answer, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            row = db.execute(
                """update work_questions set answer=%s,reviewer=%s
                where room=%s and id=%s and answer is null and not superseded returning task,run""",
                (body.answer, actor, room, question),
            ).fetchone()
            if not row:
                raise HTTPException(409, "No unanswered question found.")
            task = row[0]
            if row[1]:
                from agents import agent_runs

                run = agent_runs.load(db, room, row[1])
                if run["state"] != "waiting_for_human" or run["version"] < 1:
                    raise HTTPException(409, "The agent no longer waits for this.")
                agent_runs.note(
                    db,
                    room,
                    run,
                    {
                        "kind": "human_instruction",
                        "author": actor,
                        "text": body.answer[:2000],
                    },
                )
                agent_runs.set_task_state(db, room, run, "waiting")
                agent_runs.transition(db, room, run, "ready", reason="")
            db.execute(
                """update work_tasks set status='waiting',revision=revision+1
                where room=%s and key=%s and status='blocked'""",
                (room, task),
            )
            event(db, room, task, actor, "task.answered", question=str(question))
            return {"task": task, "answered": True}

    return router
