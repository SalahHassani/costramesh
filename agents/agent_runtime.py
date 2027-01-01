"""Advance one durable agent action on the existing background worker."""

import json
import re
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from agents import agent_actions as actions
from agents import (
    agent_messages,
    generation,
    handover,
    ledger,
    model_adapters,
    model_router,
    tool_catalog,
    tool_runtime,
    usage,
)
from agents import agent_runs as runs
from agents.agent_registry import provider_secret
from core import limits
from core.work_records import event
from knowledge import agent_memory, knowledge_index, shared_memory
from knowledge import entries as knowledge
from knowledge.context_builder import Context
from missions import coordination, planning, teamwork, workspaces
from security import access_control


@dataclass(frozen=True)
class ModelStep:
    room: int
    run: UUID
    fence: UUID
    number: int
    route: dict
    context: Context
    limit: int
    secret: str


def referenced_evidence(run, review):
    """Findings that teammates cited in delivered messages or a review packet."""
    return [
        item["id"]
        for message in run["checkpoint"].get("inbox", [])
        for item in message["evidence"]
    ] + [item["id"] for item in (review or {}).get("evidence", [])]


def deliverables(db, room, task):
    """Files and code that the latest submitted run of a task returned."""
    row = db.execute(
        """select checkpoint->'submission' from agent_runs where room=%s and task=%s
        and checkpoint ? 'submission' and state in ('verifying','completed')
        order by created desc limit 1""",
        (room, task),
    ).fetchone()
    found = (row and row[0]) or {}
    return {
        name: value
        for name, value in (
            ("files", found.get("artifacts")),
            ("workspace", found.get("workspace")),
        )
        if value
    }


# Characters of earlier results that travel inside one packet.
INLINE = 30_000


def inputs_of(db, room, subject, own):
    """Every task that this one builds on, with the version and review state of each."""
    rows = db.execute(
        """select d.requires,coalesce(t.result,''),t.revision,t.accepted
        from work_dependencies d join work_tasks t on t.room=d.room and t.key=d.requires
        where d.room=%s and d.task=%s and d.requires<>%s and t.status='completed'
        order by d.requires""",
        (room, subject, own),
    ).fetchall()
    share = INLINE
    if sum(len(row[1]) for row in rows) > INLINE:
        share = INLINE // len(rows)
    return [
        {
            "task": name,
            "revision": revision,
            "review": "accepted" if accepted else "provisional",
            "result": result[:share],
            "length": len(result),
            "truncated": len(result) > share,
            **deliverables(db, room, name),
        }
        for name, result, revision, accepted in rows
    ]


def work_packet(db, room, run, task, config):
    """Collect what an agent may know about its task, whatever runtime it uses."""
    mission = planning.mission(db, room)
    asked = teamwork.question(db, room, task["key"])
    # Whoever answers sees the results that the question is about.
    subject = asked["task"] if asked else task["key"]
    role = db.execute(
        "select role,instructions from mission_roles where room=%s and agent=%s",
        (room, run["agent"]),
    ).fetchone()
    dependencies = inputs_of(db, room, subject, task["key"])
    match_text = task["title"] + " " + task["instructions"]
    terms = list(dict.fromkeys(re.findall(r"[^\W_]{4,30}", match_text.casefold())))[:8]
    findings = []
    review = teamwork.packet(db, room, run["task"])
    if review:
        review.update(deliverables(db, room, review["task"]))
    if terms and "knowledge.read" in config["permissions"]:
        findings = knowledge.search(
            db, room, run["actor"], " OR ".join(terms), 4, shared_only=True
        )
    if "knowledge.read" in config["permissions"]:
        known = {str(row["id"]) for row in findings}
        cited = referenced_evidence(run, review)
        for eid in cited:
            if eid not in known and len(findings) < 12:
                known.add(eid)
                findings += knowledge.search(
                    db, room, run["actor"], eid, 1, shared_only=True
                )
        # What was cited is needed to judge it. A long packet loses its last entries first.
        findings.sort(key=lambda row: str(row["id"]) not in cited)
    evidence = [{"id": str(row["id"]), "version": row["version"]} for row in findings]
    evidence_context = [
        {
            **ref,
            "title": row["title"],
            "content": (row["details"].get("summary") or row["content"])[:900],
            "kind": row["kind"],
        }
        for ref, row in zip(evidence, findings, strict=True)
    ]
    team = {"agent.message", "task.delegate"}.intersection(config["permissions"])
    payload = {
        "objective": mission["objective"],
        "constraints": mission.get("constraints", ""),
        "task": task["title"],
        "instructions": task["instructions"],
        "completion_criteria": task["criteria"],
        "acceptance_contract": task.get("contract") or {},
        "required_artifact_checks": task.get("file_checks", []),
        "required_output_language": task.get("output_language")
        or mission.get("output_language"),
        "dependency_results": dependencies,
        "shared_evidence": evidence_context,
        "memory": agent_memory.recall(db, room, run, task, config),
        "shared_memory": shared_memory.recall(
            db, room, run, task, mission["objective"], config
        ),
        "recent_checkpoints": run["checkpoint"].get("journal", [])[-6:],
        "messages": run["checkpoint"].get("inbox", []),
        "teammates": agent_messages.teammates(db, room, run["agent"]) if team else [],
        "review": review,
        "handover": handover.brief(run["checkpoint"].get("handover", {})),
        "shared_edits": workspaces.beside(db, room, run["task"], run["agent"]),
        "model_steps_remaining": run["settings"]["max_steps"] - run["step_count"],
    }
    # Only when there is something: the files of the goal, and what was settled about it.
    if mission.get("goal_files"):
        payload["goal_files"] = mission["goal_files"]
    if answers := coordination.clarified(db, room):
        payload["goal_answers"] = answers
    return payload, evidence, role, review


def build_context(db, room, run, task, config):
    payload, evidence, role, review = work_packet(db, room, run, task, config)
    settings = run["settings"]
    system = "\n".join(
        dict.fromkeys(
            filter(
                None,
                [
                    actions.protocol(
                        settings["tools"],
                        settings["publish_findings"],
                        config["permissions"],
                        review is not None,
                        tool_runtime.describe(tool_runtime.offered(db, room, run)),
                    ),
                    config["instructions"],
                    config["rules"],
                    f"Mission role: {role[0]}. {role[1]}" if role else "",
                    settings["instructions"],
                ],
            )
        )
    )
    context = Context(system, [{"role": "user", "content": ""}], evidence)

    def measure():
        context.messages[0]["content"] = json.dumps(payload, ensure_ascii=False)
        return context.allowance(0)

    most = model_router.capacity(config)
    if config["provider"] == "deterministic":
        measure()
    elif limits.fit(payload, measure, most):
        shown = {item["id"] for item in payload["shared_evidence"]}
        evidence = [item for item in evidence if item["id"] in shown]
    measure()
    return Context(
        system,
        context.messages,
        evidence,
        payload["memory"],
        payload["shared_memory"],
    )


def block_task(db, room, run, state, reason, **changes):
    # Nobody should wait forever for an answer. Lost workers can still be replaced first.
    replaceable = changes.get("lost") and run["settings"].get("team")
    if (
        state != "failed"
        or replaceable
        or not teamwork.answer(db, room, run, f"No answer: {reason}", answered=False)
    ):
        runs.set_task_state(db, room, run, "blocked")
    runs.transition(db, room, run, state, reason=reason, **changes)


def work_seconds():
    """The task stays held a little longer than the model step inside it."""
    return model_adapters.lease_seconds() + 30


def own_task(db, room, run, item):
    if item["revision"] != run["task_revision"]:
        runs.cancel_for_revision(db, room, run["task"], "Task revision advanced.")
        return False
    if run["work_token"]:
        renewed = db.execute(
            """update work_leases set expires=clock_timestamp()+make_interval(secs=>%s)
            where room=%s and task=%s and token=%s returning token""",
            (work_seconds(), room, run["task"], run["work_token"]),
        ).fetchone()
        if not renewed:
            block_task(db, room, run, "failed", "Task lease unavailable.")
        return bool(renewed)
    lease = planning.start_work(db, room, run["actor"], item)
    db.execute(
        "update agent_runs set work_token=%s,task_revision=%s where room=%s and id=%s",
        (lease["lease"], lease["revision"], room, run["id"]),
    )
    db.execute(
        """update work_leases set expires=clock_timestamp()+make_interval(secs=>%s)
        where room=%s and task=%s and token=%s""",
        (work_seconds(), room, run["task"], lease["lease"]),
    )
    run.update(work_token=lease["lease"], task_revision=lease["revision"])
    return True


def recover_step(db, room, run):
    route = db.execute(
        "select route from agent_run_steps where room=%s and run=%s and step=%s",
        (room, run["id"], run["step_count"]),
    ).fetchone()[0]
    hosted = route["provider"] != "deterministic"
    db.execute(
        """update agent_run_steps set state=%s,receipt=%s where room=%s and run=%s and step=%s""",
        (
            "indeterminate" if hosted else "interrupted",
            Jsonb({"reason": "Model step lease expired."}),
            room,
            run["id"],
            run["step_count"],
        ),
    )
    if run["directive"] == "cancel":
        runs.set_task_state(db, room, run, "waiting")
        runs.transition(
            db, room, run, "cancelled", reason="Run stopped after interruption."
        )
    elif hosted:
        block_task(
            db, room, run, "indeterminate", "Provider outcome requires reconciliation."
        )
    elif run["directive"] == "pause":
        block_task(db, room, run, "paused", "Paused after interruption.")
    else:
        runs.transition(
            db, room, run, "ready", reason="Restarted an interrupted offline step."
        )


def tool_step(db, room, run, principal, policy):
    tool = actions.Tool.model_validate(run["checkpoint"]["pending_tool"])
    if tool.tool not in run["settings"]["tools"] or not policy.check(
        principal[:4], "tool.invoke", room
    ):
        block_task(db, room, run, "failed", "Tool invocation was denied.")
        return
    request = tool.model_dump(mode="json")
    previous = next(
        (
            item
            for item in reversed(run["checkpoint"].get("journal", []))
            if item.get("kind") == "tool_result" and item["request"] == request
        ),
        None,
    )
    result = previous["result"] if previous else tool_catalog.execute(tool)
    runs.note(
        db,
        room,
        run,
        {
            "kind": "tool_result",
            "request": request,
            "result": result,
            "reused": previous is not None,
        },
    )
    event(
        db,
        room,
        run["task"],
        run["actor"],
        "agent.tool.completed",
        run=str(run["id"]),
        tool=tool.tool,
    )
    runs.transition(db, room, run, "ready", pending_tool=None)


def receive_messages(db, room, run, config, held=()):
    if "agent.message" not in config["permissions"]:
        return
    received = agent_messages.deliver(db, room, run["agent"], run["id"], held=held)
    if not received:
        return
    inbox = [*run["checkpoint"].get("inbox", []), *received]
    checkpoint = {**run["checkpoint"], "inbox": inbox[-agent_messages.INBOX_LIMIT :]}
    db.execute(
        "update agent_runs set checkpoint=%s where room=%s and id=%s",
        (Jsonb(checkpoint), room, run["id"]),
    )
    run["checkpoint"] = checkpoint


def cost_unapproved(db, room, run, provider, runtime, route, reports_cost=False):
    """Stop before the first request if nobody could tell its cost and that needs a yes."""
    if not ledger.unknown_cost(
        provider, runtime, route.get("model") or "", reports_cost
    ):
        return False
    rule = ledger.policy(db, room, run["agent"])
    if rule == "refuse":
        block_task(
            db,
            room,
            run,
            "failed",
            "Work of unknown cost is not allowed in this sandbox.",
        )
        return True
    if (
        rule == "approve"
        and not run["settings"].get("allow_unknown_cost")
        and not run["checkpoint"].get("cost_approved")
    ):
        reason = "Nobody can tell what this agent will cost. A person must approve it."
        block_task(db, room, run, "paused", reason, cost_review=True)
        return True
    return False


def wait_for_budget(db, room, run, reason):
    """Leave the run queued. No step is used, and it looks again after a settlement or
    a few seconds, whichever comes first."""
    first = "budget_wait" not in run["checkpoint"]
    db.execute(
        """update agent_runs set checkpoint=jsonb_set(checkpoint,'{budget_wait}',
          jsonb_build_object('reason',%s::text,'retry_at',clock_timestamp()+interval '5 seconds'))
        where room=%s and id=%s""",
        (reason, room, run["id"]),
    )
    if first:
        event(
            db,
            room,
            run["task"],
            run["actor"],
            "agent.run.waiting_for_budget",
            run=str(run["id"]),
            agent=str(run["agent"]),
            reason=reason,
        )


def prepare_step(db, room, run, item, config):
    if run["step_count"] >= run["settings"]["max_steps"]:
        block_task(db, room, run, "failed", "Model step limit reached.")
        return None
    receive_messages(db, room, run, config)
    context = build_context(db, room, run, item, config)
    cut = [
        entry["task"]
        for entry in json.loads(context.messages[0]["content"])["dependency_results"]
        if entry["truncated"]
    ]
    if cut:
        # A model called from here cannot fetch the rest, so it must not guess it.
        reason = (
            "These inputs are too long to pass on in full: "
            + ", ".join(cut)
            + ". Give the task to a command line agent, or shorten or split the inputs."
        )
        block_task(db, room, run, "failed", reason)
        return None
    size = context.allowance(0)
    if config["provider"] != "deterministic" and size > (
        most := model_router.capacity(config)
    ):
        block_task(
            db,
            room,
            run,
            "failed",
            f"The task and its inputs take about {size} bytes and the model takes "
            f"{most}. Shorten the instructions, split the inputs, or use a model "
            "with a larger context.",
        )
        return None
    language = item.get("output_language") or planning.mission(db, room).get(
        "output_language"
    )
    request = generation.Request(
        key=str(run["id"]),
        agent=run["agent"],
        preference=run["settings"]["preference"],
        output_language=language,
    )
    try:
        route = generation.choose(
            config,
            request,
            context.allowance(0),
            required_json=True,
            stats=model_router.recent(db, room, run["agent"]),
        )
        secret = (
            provider_secret(db, room, run["agent"], route["provider"])
            if route["provider"] in ("openai", "anthropic")
            else ""
        )
        limit = config["max_output_tokens"]
        reserved = (
            0 if route["provider"] == "deterministic" else context.allowance(limit)
        )
        if cost_unapproved(db, room, run, route["provider"], "native", route):
            return None
        held = usage.reserve(
            db,
            room,
            run["agent"],
            reserved,
            config.get("token_budget", 30000),
            route,
            limit,
            run["task"],
        )
    except usage.Busy as error:
        wait_for_budget(db, room, run, str(error.detail))
        return None
    except HTTPException as error:
        block_task(db, room, run, "failed", str(error.detail))
        return None
    run["checkpoint"].pop("budget_wait", None)
    route["evidence"] = context.evidence
    fence = uuid4()
    number = run["step_count"] + 1
    runs.transition(
        db,
        room,
        run,
        "running",
        trace={
            "attempt": number,
            "runtime": "native",
            "provider": route["provider"],
            "model": route.get("model"),
        },
    )
    runs.provided(
        db,
        room,
        run,
        number,
        [context.system, context.messages],
        context.evidence,
    )
    agent_memory.used(db, room, run, context.memory)
    shared_memory.used(db, room, run, context.shared_memory)
    db.execute(
        """update agent_runs set fence=%s,deadline=clock_timestamp()+make_interval(secs=>%s),
        step_count=%s where room=%s and id=%s""",
        (fence, model_adapters.lease_seconds(), number, room, run["id"]),
    )
    # The profile that this step was built from. Authorization has checked that it is current.
    route["agent_revision"] = run["agent_revision"]
    db.execute(
        """insert into agent_run_steps(room,run,step,state,route,reservation)
        values(%s,%s,%s,'running',%s,%s)""",
        (room, run["id"], number, Jsonb(route), reserved),
    )
    if reserved:
        ledger.begin(
            db,
            room,
            held,
            reference=f"run:{run['id']}:{number}",
            run=run["id"],
            step=number,
            requests=1,
        )
    return ModelStep(room, run["id"], fence, number, route, context, limit, secret)


def claim(store, policy):
    with store.connect() as db:
        candidate = db.execute(
            """select r.id,a.id from agent_runs a join rooms r on r.id=a.room
            join work_tasks t on t.room=a.room and t.key=a.task
            join agents g on g.room=a.room and g.id=a.agent
            where a.settings->>'runtime' is distinct from 'external'
              and (not g.paused or a.state='running')
              and (not exists(select 1 from primary_missions h where h.room=a.room and h.halted)
                or a.state='running') and ((a.state='waiting_for_tool'
                and not coalesce(a.checkpoint->'pending_tool' ? 'execution',false) and (
                not coalesce((a.checkpoint->>'tool_review')::boolean,false)
                or coalesce((a.checkpoint->>'tool_approved')::boolean,false))) or
              (a.state='running' and a.deadline<=clock_timestamp()) or
              (a.state='ready' and (t.revision<>a.task_revision
                or inputs_ready(a.room,a.task))))
              and (a.state<>'ready' or coalesce((a.checkpoint->'budget_wait'->>'retry_at')
                ::timestamptz,'-infinity')<=clock_timestamp())
            order by a.created,a.id limit 1 for update of r skip locked"""
        ).fetchone()
        if not candidate:
            return False
        room, rid = candidate
        run = runs.load(db, room, rid)
        due = db.execute(
            "select deadline<=clock_timestamp() from agent_runs where room=%s and id=%s",
            (room, rid),
        ).fetchone()[0]
        if run["state"] not in ("ready", "waiting_for_tool") and not (
            run["state"] == "running" and due
        ):
            return False
        item = runs.task(db, room, run["task"])
        if item["revision"] != run["task_revision"]:
            runs.cancel_for_revision(db, room, run["task"], "Task revision advanced.")
            return True
        if run["state"] == "running":
            recover_step(db, room, run)
            return True
        principal = runs.authorized(db, room, run, policy)
        if not principal:
            runs.set_task_state(db, room, run, "waiting")
            runs.transition(
                db, room, run, "cancelled", reason="Run authorization changed."
            )
            return True
        if not own_task(db, room, run, item):
            return True
        if run["state"] == "waiting_for_tool":
            if run["checkpoint"].get("tool_review") and not run["checkpoint"].get(
                "tool_approved"
            ):
                return False
            tool_step(db, room, run, principal, policy)
            return True
        return prepare_step(db, room, run, item, principal[7]) or True


def submit(db, room, run, action, refs, **delivered):
    if teamwork.answer(db, room, run, action.summary):
        runs.transition(db, room, run, "completed")
        return
    seen = {ref["id"]: ref["version"] for ref in run["checkpoint"].get("evidence", [])}
    seen.update({ref["id"]: ref["version"] for ref in refs})
    selected = [str(eid) for eid in dict.fromkeys(action.evidence)]
    if not set(selected).issubset(seen):
        raise ValueError(
            "Submission referenced evidence outside the authorized context."
        )
    verification = []
    for eid in selected:
        latest = knowledge_index.current_evidence(db, room, eid)
        if latest != (seen[eid], True):
            raise ValueError("Submission referenced evidence that has changed.")
        verification.append({"id": eid, "version": seen[eid]})
    runs.set_task_state(db, room, run, "blocked")
    runs.transition(
        db,
        room,
        run,
        "verifying",
        submission={
            "summary": action.summary,
            "limitations": action.limitations,
            "evidence": verification,
            **{name: value for name, value in delivered.items() if value},
        },
        verification={
            "structured_submission": True,
            "references_current": True,
            "human_review": "pending",
        },
    )
    teamwork.request_required(db, room, run)


def send_message(db, room, run, principal, action, position=""):
    if "agent.message" not in principal[7]["permissions"]:
        raise ValueError("Messages need the agent.message permission.")
    sent = db.execute(
        "select count(*) from message_envelopes where room=%s and run=%s",
        (room, run["id"]),
    ).fetchone()[0]
    if sent >= agent_messages.RUN_LIMIT:
        raise ValueError("This run has already sent its limit of messages.")
    body = agent_messages.Outgoing.model_validate(action.model_dump(exclude={"action"}))
    result = agent_messages.send(
        db,
        room,
        author=f"agent:{run['agent']}",
        owner=run["actor"],
        key=f"{run['id']}:{run['step_count']}{position}",
        body=body,
        sender=run["agent"],
        run=run["id"],
        task=run["task"],
    )
    return {
        "kind": "message_sent",
        "cursor": result["cursor"],
        "audience": body.audience,
        "recipients": [str(agent) for agent in result["recipients"]],
        "text": body.text[:400],
    }


def delegate(db, room, run, principal, action):
    if "task.delegate" not in principal[7]["permissions"]:
        raise ValueError("Delegation needs the task.delegate permission.")
    did, state = teamwork.propose(db, room, run, action)
    if state == "pending" and action.wait:
        runs.set_task_state(db, room, run, "blocked")
        runs.transition(
            db,
            room,
            run,
            "waiting_for_human",
            reason="A coordinator must review the proposed delegation.",
            delegation=str(did),
        )
        return None
    return {"kind": "delegation_" + state, "id": str(did)}


def ask_review(db, room, run, principal, action):
    if "agent.message" not in principal[7]["permissions"]:
        raise ValueError("Requesting a review needs the agent.message permission.")
    if teamwork.packet(db, room, run["task"]):
        raise ValueError("A review cannot request another review.")
    evidence = agent_messages.references(db, room, action.evidence)
    rid, key = teamwork.request_review(
        db,
        room,
        run,
        action.reviewer,
        action.claim,
        evidence,
        f"agent:{run['agent']}",
    )
    if action.wait:
        teamwork.depend(db, room, run, [key])
    if teamwork.authorized_team(db, room, run, action.reviewer):
        teamwork.dispatch(db, room, run, key, action.reviewer)
    return {"kind": "review_requested", "id": str(rid), "task": key}


def ask_agent(db, room, run, principal, action):
    if "agent.message" not in principal[7]["permissions"]:
        raise ValueError("Questions need the agent.message permission.")
    key = teamwork.ask(db, room, run, action.to, action.question)
    return {
        "kind": "question_asked",
        "task": key,
        "to": str(action.to),
        "text": action.question[:400],
    }


def hand_off(db, room, run, principal, action):
    """Pass the task on, with a note. A person decides unless the team is authorized."""
    if "agent.message" not in principal[7]["permissions"]:
        raise ValueError("Handing work over needs the agent.message permission.")
    if teamwork.packet(db, room, run["task"]) or teamwork.question(
        db, room, run["task"]
    ):
        raise ValueError("Reviews and answers cannot be handed over.")
    from missions.orchestration import reassign

    agent_messages.send(
        db,
        room,
        author=f"agent:{run['agent']}",
        owner=run["actor"],
        key=f"{run['id']}:{run['step_count']}:handoff",
        body=agent_messages.Outgoing(text=action.note, to=[action.to], kind="handoff"),
        sender=run["agent"],
        run=run["id"],
        task=run["task"],
    )
    if str(action.to) in run["settings"].get("tried", []):
        raise ValueError("That agent already had this task.")
    if teamwork.authorized_team(db, room, run, action.to):
        reassign(
            db,
            room,
            run,
            action.to,
            action.note[:200],
            f"agent:{run['agent']}",
            settled=True,
            parts=action.model_dump(include=set(handover.PARTS)),
        )
        return
    name = db.execute(
        "select name from agents where room=%s and id=%s", (room, action.to)
    ).fetchone()[0]
    block_task(
        db, room, run, "failed", f"Suggests handing over to {name}: {action.note}"[:600]
    )
    return


def ask_person(db, room, run, action):
    db.execute(
        "update work_questions set superseded=true where room=%s and task=%s and answer is null",
        (room, run["task"]),
    )
    db.execute(
        """insert into work_questions(room,id,task,actor,question,agent,run,details)
        values(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            uuid4(),
            run["task"],
            run["actor"],
            action.question,
            run["agent"],
            run["id"],
            Jsonb(action.model_dump(exclude={"action", "question"})),
        ),
    )
    block_task(db, room, run, "waiting_for_human", action.question)


def call_tool(db, room, run, _principal, action):
    tool_runtime.propose(db, room, run, action)


def problem(error):
    """Describe a rejected request without repeating the model's input."""
    if isinstance(error, HTTPException):
        return str(error.detail)
    if isinstance(error, ValidationError):
        return error.errors(include_input=False)[0]["msg"]
    return str(error)


def cooperate(db, room, run, principal, action, apply):
    """Apply a teamwork request. A refused one is recorded, and the run continues."""
    try:
        with db.transaction():
            item = apply(db, room, run, principal, action)
    except (ValueError, HTTPException) as error:
        run.update(runs.load(db, room, run["id"]))
        item = {"kind": action.action + "_rejected", "reason": problem(error)[:400]}
        event(
            db,
            room,
            run["task"],
            f"agent:{run['agent']}",
            "agent.tool.refused"
            if action.action == "call_tool"
            else "agent.request.refused",
            run=str(run["id"]),
            request=action.action,
            reason=item["reason"],
            **({"tool": action.tool} if action.action == "call_tool" else {}),
        )
    if item:
        runs.note(db, room, run, item)
        runs.transition(db, room, run, "ready")


def apply_action(db, room, run, principal, policy, output, refs):
    action = actions.ADAPTER.validate_json(actions.document(output))
    if isinstance(action, actions.Tool):
        if (
            action.tool not in run["settings"]["tools"]
            or not tool_catalog.approved(principal[7], {action.tool})
            or not policy.check(principal[:4], "tool.invoke", room)
        ):
            raise ValueError("Model requested an unauthorized tool.")
        required = action.tool in principal[7].get("review_tools", [])
        runs.transition(
            db,
            room,
            run,
            "waiting_for_tool",
            pending_tool=action.model_dump(mode="json"),
            tool_review=required,
            tool_approved=not required,
        )
        if required:
            event(
                db,
                room,
                run["task"],
                run["actor"],
                "agent.tool.review_requested",
                run=str(run["id"]),
                tool=action.tool,
            )
        return
    if isinstance(action, actions.CallTool):
        if not policy.check(principal[:4], "tool.invoke", room):
            raise ValueError("Tools are not allowed for this run.")
        cooperate(db, room, run, principal, action, call_tool)
        return
    if isinstance(action, actions.Question):
        ask_person(db, room, run, action)
        return
    if isinstance(action, actions.Delegate):
        cooperate(db, room, run, principal, action, delegate)
        return
    if isinstance(action, actions.AskAgent):
        cooperate(db, room, run, principal, action, ask_agent)
        return
    if isinstance(action, actions.HandOff):
        cooperate(db, room, run, principal, action, hand_off)
        return
    if isinstance(action, actions.RequestReview):
        cooperate(db, room, run, principal, action, ask_review)
        return
    if isinstance(action, actions.Review):
        teamwork.record_verdict(db, room, run, action)
        return
    if isinstance(action, actions.Blocked):
        block_task(db, room, run, "failed", action.reason)
        return
    if isinstance(action, actions.Message):
        cooperate(db, room, run, principal, action, send_message)
        return
    if isinstance(action, actions.Submit):
        if teamwork.packet(db, room, run["task"]):
            raise ValueError("A review task needs a verdict.")
        submit(db, room, run, action, refs)
        agent_memory.remember(db, room, run, principal[7], action.remember)
        shared_memory.contribute(
            db, room, run, principal[7], action.share, action.assess
        )
        return
    if isinstance(action, actions.Finding):
        if not run["settings"]["publish_findings"] or not policy.check(
            principal[:4], "studio.write", room
        ):
            raise ValueError("Model requested unauthorized publication.")
        eid = uuid4()
        entry = knowledge.Entry(
            title=action.title, content=action.content, visibility="sandbox"
        )
        db.execute(
            "insert into knowledge_entries(room,id,owner,visibility) values(%s,%s,%s,'sandbox')",
            (room, eid, run["actor"]),
        )
        knowledge.publish(db, room, run["actor"], eid, 1, "sandbox", entry)
        item = {"kind": "finding", "id": str(eid), "title": action.title}
        refs = [*refs, {"id": str(eid), "version": 1}]
        event(
            db,
            room,
            run["task"],
            run["actor"],
            "agent.knowledge.published",
            run=str(run["id"]),
            entry=str(eid),
        )
    else:
        item = {"kind": "progress", "text": action.note}
    runs.note(db, room, run, item)
    combined = {
        ref["id"]: ref for ref in [*run["checkpoint"].get("evidence", []), *refs]
    }
    runs.transition(db, room, run, "ready", evidence=list(combined.values())[-24:])


def finish(store, policy, step, state, output, receipt):
    with store.connect() as db:
        if not db.execute(
            "select 1 from rooms where id=%s for update", (step.room,)
        ).fetchone():
            return
        if not db.execute(
            """select 1 from agent_runs a join work_leases l
                 on l.room=a.room and l.task=a.task and l.token=a.work_token
            where a.room=%s and a.id=%s and a.state='running' and a.fence=%s
              and a.deadline>clock_timestamp() and l.expires>clock_timestamp()""",
            (step.room, step.run, step.fence),
        ).fetchone():
            return
        charged = (
            receipt["input_tokens"] + receipt["output_tokens"]
            if "input_tokens" in receipt
            else None
        )
        # An answer without a count still charges the allowance what was set aside for
        # it. That is a budget figure, never shown as a measured number.
        changed = db.execute(
            """update agent_run_steps set state=%s,receipt=%s,
               charged=coalesce(%s,case when %s then reservation end)
               where room=%s and run=%s and step=%s and state='running'
               returning step""",
            (
                state,
                Jsonb(receipt),
                charged,
                receipt.get("usage") == "not reported",
                step.room,
                step.run,
                step.number,
            ),
        ).fetchone()
        if not changed:
            return
        run = runs.load(db, step.room, step.run)
        if state == "failed":  # Every model refused the request before it did anything.
            ledger.unused(db, step.room, f"run:{step.run}:{step.number}")
        ledger.record(
            db,
            step.room,
            f"run:{step.run}:{step.number}",
            run["agent"],
            receipt,
            step.route,
            step.run,
            step.number,
        )
        principal = runs.authorized(db, step.room, run, policy)
        if run["directive"] == "cancel" or not principal:
            runs.set_task_state(db, step.room, run, "waiting")
            runs.transition(
                db,
                step.room,
                run,
                "cancelled",
                reason="Run stopped before applying output.",
            )
        elif state == "indeterminate":
            block_task(
                db,
                step.room,
                run,
                "indeterminate",
                "Provider outcome requires reconciliation.",
            )
        elif run["directive"] == "pause":
            block_task(
                db, step.room, run, "paused", "Paused before applying model output."
            )
        elif state == "incomplete":
            block_task(
                db,
                step.room,
                run,
                "failed",
                "The answer is incomplete and was not used. "
                + model_adapters.cut_reason(receipt["stop"])
                + (
                    " Raise the agent's maximum output tokens and start again."
                    if receipt["stop"] in ("length", "max_tokens")
                    else ""
                ),
            )
        elif state != "completed":
            block_task(
                db,
                step.room,
                run,
                "failed",
                "No usable response from the model.",
                lost=True,
            )
        else:
            try:
                with db.transaction():
                    # From here on the agent decides, and records name it as the cause.
                    access_control.act(db, f"agent:{run['agent']}")
                    apply_action(
                        db,
                        step.room,
                        run,
                        principal,
                        policy,
                        output,
                        step.context.evidence,
                    )
            except (ValueError, HTTPException):
                run = runs.load(db, step.room, step.run)
                block_task(
                    db,
                    step.room,
                    run,
                    "failed",
                    "The model returned an invalid or unauthorized action.",
                )


def gate(store, policy, step):
    approved: list = []

    def check(db):
        if not db.execute(
            """select 1 from agent_runs where room=%s and id=%s and state='running'
              and fence=%s and deadline>clock_timestamp() and directive is null""",
            (step.room, step.run, step.fence),
        ).fetchone():
            return False
        # Each request, also one to a fallback model, gets the whole time.
        db.execute(
            """update agent_runs set deadline=clock_timestamp()+make_interval(secs=>%s)
              where room=%s and id=%s""",
            (model_adapters.lease_seconds(), step.room, step.run),
        )
        run = runs.load(db, step.room, step.run)
        db.execute(
            """update work_leases set expires=clock_timestamp()+make_interval(secs=>%s)
              where room=%s and token=%s and expires>clock_timestamp()""",
            (work_seconds(), step.room, run["work_token"]),
        )
        approved[:] = [
            run["settings"].get("allow_unknown_cost")
            or run["checkpoint"].get("cost_approved")
        ]
        return bool(runs.authorized(db, step.room, run, policy))

    reserved = 0
    if step.route["provider"] != "deterministic":
        reserved = step.context.allowance(step.limit)
    with store.connect() as db:
        check(db)
    return generation.calls(
        store,
        step.room,
        f"run:{step.run}:{step.number}",
        step.route,
        reserved,
        step.limit,
        check,
        approved=bool(approved and approved[0]),
    )


def dispatch(store, policy):
    step = claim(store, policy)
    if isinstance(step, ModelStep):
        started = monotonic()
        state, text, receipt = generation.run_model(
            step.route,
            step.secret,
            step.context.system,
            step.context.messages,
            step.limit,
            gate(store, policy, step),
        )
        receipt["latency_ms"] = round((monotonic() - started) * 1000)
        finish(store, policy, step, state, text, receipt)
    return bool(step)
