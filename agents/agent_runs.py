"""Mission task run records, validated transitions and human controls."""

import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from agents import agent_actions, capabilities, ledger, tool_catalog
from core import hooks, languages
from core.work_records import (
    ACTIVE,
    admit,
    artifacts,
    close_tool_requests,
    delivered,
    event,
    leave_waiting,
)
from missions import contracts, planning, repositories
from security import trust
from security.access_control import protected

TRANSITIONS = {
    "ready": {"running", "paused", "failed", "cancelled"},
    "running": {
        "ready",
        "waiting_for_tool",
        "waiting_for_human",
        "verifying",
        "completed",
        "paused",
        "failed",
        "cancelled",
        "indeterminate",
    },
    "waiting_for_tool": {"ready", "paused", "failed", "cancelled"},
    "waiting_for_human": {"ready", "cancelled"},
    "verifying": {"completed", "ready", "cancelled"},
    "paused": {"ready", "failed", "cancelled"},
    "indeterminate": {"paused", "cancelled"},
    "failed": {"ready"},
}
SCHEMA = """
create table agent_runs(
 room bigint not null, id uuid not null, task text not null, agent uuid not null,
 actor text not null, nonce text not null, actor_digest bytea not null,
 agent_revision int not null, credential_digest bytea, task_revision int not null,
 state text not null check(state in ('ready','running','waiting_for_tool','waiting_for_human',
   'verifying','completed','failed','cancelled','paused','indeterminate')),
 settings jsonb not null, checkpoint jsonb not null default '{}'::jsonb,
 work_token uuid, fence uuid, deadline timestamptz, directive text,
 step_count int not null default 0, version int not null default 1,
 created timestamptz not null default clock_timestamp(), primary key(room,id),
 unique(room,actor,nonce), foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,agent) references agents(room,id) on delete cascade,
 foreign key(room,actor) references assignments(room,name));
create unique index agent_run_active_task on agent_runs(room,task)
 where state in ('ready','running','waiting_for_tool','waiting_for_human','verifying','paused','indeterminate');
create index agent_run_due on agent_runs(state,deadline,created);
create table agent_run_steps(
 room bigint not null, run uuid not null, step int not null, state text not null,
 route jsonb not null, reservation int not null check(reservation>=0),
 receipt jsonb, charged int, started timestamptz not null default clock_timestamp(),
 primary key(room,run,step), foreign key(room,run) references agent_runs(room,id) on delete cascade);
"""


ORIGIN = ("team", "tried")


class External(BaseModel):
    """What an external agent may do in its own environment during one run."""

    model_config = ConfigDict(extra="forbid")
    access: Literal["read", "write"] = "write"
    commands: bool = False
    isolated: bool = False  # Only a worker that uses containers may take the run.


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=100)
    task: planning.TaskKey
    allow_provider: bool = False
    allow_unknown_cost: bool = False
    tools: set[agent_actions.ToolName] = Field(default_factory=set)
    connected_tools: set[str] = Field(default_factory=set, max_length=24)
    publish_findings: bool = False
    max_steps: int = Field(default=6, ge=2, le=12)
    instructions: str = Field(default="", max_length=2000)
    preference: Literal["balanced", "economy", "quality"] = "balanced"
    external: External = Field(default_factory=External)


class Control(BaseModel):
    action: Literal[
        "pause",
        "resume",
        "cancel",
        "answer",
        "accept",
        "revise",
        "reconcile",
        "retry",
        "approve_tool",
        "reject_tool",
        "approve_cost",
    ]
    version: int = Field(ge=1)
    message: str = Field(default="", max_length=2000)
    without_reviews: bool = False
    without_contract: bool = False
    # The person checked the conditions that no program can decide.
    confirmed: bool = False
    charged_tokens: int | None = Field(default=None, ge=0, le=10_000_000)


def load(db, room, run):
    cursor = db.execute(
        """select id,task,agent,actor,actor_digest,agent_revision,credential_digest,task_revision,
        state,settings,checkpoint,work_token,fence,deadline,directive,step_count,version,created
        from agent_runs where room=%s and id=%s""",
        (room, run),
    )
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Agent run unavailable.")
    return dict(zip((column.name for column in cursor.description), row))


def present(run):
    return {
        key: run[key]
        for key in (
            "id",
            "task",
            "agent",
            "actor",
            "state",
            "checkpoint",
            "directive",
            "step_count",
            "version",
            "created",
        )
    }


def used(db, room, runs):
    """Tokens that the runtimes reported for each run. Numbers only, never content.

    `unreported` counts the attempts that gave no number, so that a sum without them is
    not taken for the whole."""
    found = {
        row[0]: row[1:]
        for row in db.execute(
            """select run,sum(input_tokens)::bigint,sum(cached_input_tokens)::bigint,
              sum(output_tokens)::bigint from usage_records
            where room=%s and run=any(%s) and settled group by run""",
            (room, [run["id"] for run in runs]),
        )
    }
    silent = dict(
        db.execute(
            """select run,count(*) from usage_records
            where room=%s and run=any(%s) and state='unknown' group by run""",
            (room, [run["id"] for run in runs]),
        ).fetchall()
    )
    names = ("input_tokens", "cached_input_tokens", "output_tokens")
    for run in runs:
        spent = (
            dict(zip(names, found[run["id"]], strict=True))
            if run["id"] in found
            else {}
        )
        if run["id"] in silent:
            spent["unreported"] = silent[run["id"]]
        run["usage"] = spent or None
    return runs


def noted(db, room, runs):
    """The profile revision that each run was given. A run without an attempt has none.
    Attempts from before the note was made say "unknown", and nothing is guessed."""
    found = dict(
        db.execute(
            """select run,case when count(*)=count(route->>'agent_revision')
              then max((route->>'agent_revision')::int) end
            from agent_run_steps where room=%s and run=any(%s) group by run""",
            (room, [run["id"] for run in runs]),
        ).fetchall()
    )
    for run in runs:
        revision = found.get(run["id"])
        run["profile_revision"] = (
            None if run["id"] not in found else revision or "unknown"
        )
    return runs


def transition(db, room, run, next_state, *, trace=None, **changes):
    if next_state not in TRANSITIONS.get(run["state"], set()):
        raise HTTPException(409, "That action is unavailable in the current run state.")
    if run["state"] == "waiting_for_human":
        leave_waiting(db, room, run)
    if run["state"] == "waiting_for_tool":
        close_tool_requests(db, room, run)
    checkpoint = {**run["checkpoint"], **changes}
    db.execute(
        """update agent_runs set state=%s,checkpoint=%s,version=version+1,
           fence=null,deadline=null,directive=null where room=%s and id=%s""",
        (next_state, Jsonb(checkpoint), room, run["id"]),
    )
    event(
        db,
        room,
        run["task"],
        run["actor"],
        "agent.run." + next_state,
        run=str(run["id"]),
        agent=str(run["agent"]),
        **({"attempt": run["step_count"]} | (trace or {})),
        **({"reason": str(changes["reason"])[:400]} if changes.get("reason") else {}),
    )
    if next_state == "failed" or (next_state == "completed" and "reviewer" in changes):
        hooks.call("run_ended", db, room, run, next_state, changes)
    run.update(
        state=next_state,
        checkpoint=checkpoint,
        directive=None,
        version=run["version"] + 1,
    )


def provided(db, room, run, attempt, content, evidence, parts=()):
    """Note what an attempt got to read, as a digest. The content can be private and long."""
    text = json.dumps(content, sort_keys=True, default=str)
    event(
        db,
        room,
        run["task"],
        "system",
        "agent.context.provided",
        run=str(run["id"]),
        agent=str(run["agent"]),
        attempt=attempt,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        characters=len(text),
        parts=list(parts),
        evidence=[ref["id"] for ref in evidence],
    )


def close_step(db, room, run, state, receipt):
    db.execute(
        """update agent_run_steps set state=%s,receipt=%s::jsonb||jsonb_build_object('elapsed_ms',
          round(extract(epoch from clock_timestamp()-started)*1000))
        where room=%s and run=%s and step=%s and state='running'""",
        (state, Jsonb(receipt), room, run["id"], run["step_count"]),
    )


def note(db, room, run, item):
    previous = run["checkpoint"].get("journal", [])
    checkpoint = {**run["checkpoint"], "journal": [*previous[-15:], item]}
    db.execute(
        "update agent_runs set checkpoint=%s,version=version+1 where room=%s and id=%s",
        (Jsonb(checkpoint), room, run["id"]),
    )
    run.update(checkpoint=checkpoint, version=run["version"] + 1)


def task(db, room, key):
    cursor = db.execute(
        """select t.key,t.body,t.status,t.revision,inputs_ready(t.room,t.key)
        from work_tasks t where t.room=%s and t.key=%s""",
        (room, key),
    )
    found = cursor.fetchone()
    if not found:
        raise HTTPException(404, "Mission task unavailable.")
    key, body, status, revision, ready = found
    return {**body, "key": key, "status": status, "revision": revision, "ready": ready}


def match(config, item, mission):
    return languages.technologies(
        config["capabilities"],
        [*item.get("capabilities", []), *item.get("technologies", [])],
    ) and languages.supports(
        config["languages"],
        [
            item.get(field) or mission.get(field)
            for field in ("source_language", "working_language", "output_language")
        ],
    )


def principal(db, room, agent, actor):
    return db.execute(
        """select a.name,a.powers,a.role,r.security,k.digest,g.revision,
                  sha256(c.ciphertext),g.config
        from rooms r join agents g on g.room=r.id and g.shared and g.owner=%s
        join assignments a on a.room=r.id and a.name=g.owner and a.human
        join member_keys k on k.room=a.room and k.name=a.name
        left join agent_credentials c on c.room=g.room and c.agent=g.id
        where r.id=%s and g.id=%s and r.security='key' and r.expires>now() and k.expires>now()
          and g.config->'permissions' ? 'task.execute'""",
        (actor, room, agent),
    ).fetchone()


def authorized(db, room, run, policy):
    current = principal(db, room, run["agent"], run["actor"])
    if (
        current
        and tuple(current[4:7])
        == (run["actor_digest"], run["agent_revision"], run["credential_digest"])
        and policy.check(current[:4], "mission.manage", room)
    ):
        return current
    return None


def set_task_state(db, room, run, status, result=None, accepted=None):
    """A finished task names who accepted it. An agent's own word never fills that in."""
    if run["work_token"]:
        db.execute(
            "delete from work_leases where room=%s and task=%s and token=%s",
            (room, run["task"], run["work_token"]),
        )
    revision = db.execute(
        """update work_tasks set status=%s,result=%s,accepted=%s,revision=revision+1
        where room=%s and key=%s and revision=%s returning revision""",
        (status, result, accepted, room, run["task"], run["task_revision"]),
    ).fetchone()
    if not revision:
        raise HTTPException(409, "The mission task changed while the run was active.")
    db.execute(
        "update agent_runs set work_token=null,task_revision=%s where room=%s and id=%s",
        (revision[0], room, run["id"]),
    )
    run.update(work_token=None, task_revision=revision[0])


@hooks.provides("mission_reopened")
def cancel_for_revision(db, room, key, reason):
    row = db.execute(
        "select id from agent_runs where room=%s and task=%s and state=any(%s)",
        (room, key, list(ACTIVE)),
    ).fetchone()
    if not row:
        return
    run = load(db, room, row[0])
    if run["state"] == "running":
        db.execute(
            """update agent_run_steps set state=case when route->>'provider' in ('deterministic','external')
                then 'cancelled' else 'indeterminate' end
            where room=%s and run=%s and state='running'""",
            (room, run["id"]),
        )
    transition(db, room, run, "cancelled", reason=reason)


def create(db, room, actor, body, **origin):
    """Queue a run. Origin records which team or earlier run it came from."""
    previous = db.execute(
        "select id,settings from agent_runs where room=%s and actor=%s and nonce=%s",
        (room, actor, body.key),
    ).fetchone()
    settings = body.model_dump(
        mode="json", exclude={"key", "task", "tools", "connected_tools", "external"}
    )
    if body.connected_tools:
        settings["connected_tools"] = sorted(body.connected_tools)
    if not body.allow_unknown_cost:  # Requests from before M63 do not have it.
        del settings["allow_unknown_cost"]
    settings["tools"] = sorted(body.tools)
    if previous:
        run = load(db, room, previous[0])
        limits = body.external.model_dump()
        if previous[1].get("runtime") == "external":
            settings.update(runtime="external", external=limits)
        asked = {name: item for name, item in previous[1].items() if name not in ORIGIN}
        if "external" in asked:  # Runs from before a new limit lack its default.
            asked["external"] = External(**asked["external"]).model_dump()
        if run["task"] != body.task or asked != settings:
            raise HTTPException(409, "The run key already names a different request.")
        return present(run)
    admit(db, room)
    item = task(db, room, body.task)
    if item["status"] != "waiting" or not item.get("assignee"):
        raise HTTPException(
            409, "Choose a waiting task assigned to one of your shared agents."
        )
    if db.execute(
        "select 1 from wasm_jobs where room=%s and task=%s", (room, body.task)
    ).fetchone():
        raise HTTPException(409, "An isolated tool already owns this task.")
    agent = UUID(item["assignee"])
    identity = principal(db, room, agent, actor)
    if not identity:
        raise HTTPException(
            403, "Use your own shared agent with task execution permission."
        )
    config = identity[7]
    if not match(config, item, planning.mission(db, room)):
        raise HTTPException(
            409,
            "The agent cannot meet the task's capability and language requirements.",
        )
    needs = item.get("requires") or []
    if reasons := capabilities.unmet(db, room, agent, needs):
        raise HTTPException(409, "The agent lacks: " + " ".join(reasons))
    if config["provider"] == "external":
        if body.tools or body.connected_tools:
            raise HTTPException(
                422, "External agents use the tools of their own runtime."
            )
        if not db.execute(
            """select 1 from gateway_credentials where room=%s and agent=%s and revoked is null
            and expires>now()""",
            (room, agent),
        ).fetchone():
            raise HTTPException(409, "Connect a worker to this external agent first.")
        settings.update(runtime="external", external=body.external.model_dump())
    capabilities.chosen(
        needs,
        {"connected_tools": [], **settings},
        config["provider"] == "external",
    )
    if not tool_catalog.approved(config, body.tools):
        raise HTTPException(403, "The run requests a tool outside the agent profile.")
    if body.connected_tools and not (
        body.connected_tools <= hooks.call("granted_tools", db, room, agent).keys()
    ):
        raise HTTPException(403, "Grant the connected tools to this agent first.")
    if config["provider"] != "deterministic" and not body.allow_provider:
        raise HTTPException(403, "Explicitly authorize the configured model service.")
    if config["provider"] in ("openai", "anthropic") and not identity[6]:
        raise HTTPException(409, "Configure the agent's provider key first.")
    if body.publish_findings and "knowledge.publish" not in config["permissions"]:
        raise HTTPException(403, "The agent lacks permission to publish findings.")
    settings.update({name: item for name, item in origin.items() if item})
    rid = uuid4()
    if not db.execute(
        """insert into agent_runs(room,id,task,agent,actor,nonce,actor_digest,agent_revision,
            credential_digest,task_revision,state,settings)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ready',%s) on conflict do nothing returning id""",
        (
            room,
            rid,
            body.task,
            agent,
            actor,
            body.key,
            *identity[4:7],
            item["revision"],
            Jsonb(settings),
        ),
    ).fetchone():
        raise HTTPException(409, "This task already has an active run.")
    event(db, room, body.task, actor, "agent.run.ready", run=str(rid), agent=str(agent))
    return present(load(db, room, rid))


def control(db, room, rid, actor, body, policy):
    run = load(db, room, rid)
    if run["version"] != body.version:
        raise HTTPException(409, "The run changed. Refresh before updating it.")
    state, action = run["state"], body.action
    if action in (
        "answer",
        "accept",
        "revise",
        "resume",
        "retry",
        "approve_cost",
    ) and not authorized(db, room, run, policy):
        raise HTTPException(
            409, "Run authorization changed. Cancel and create a fresh run."
        )
    if action in ("approve_tool", "reject_tool"):
        if (
            state != "waiting_for_tool"
            or not run["checkpoint"].get("tool_review")
            or run["checkpoint"].get("tool_approved")
        ):
            raise HTTPException(409, "No tool approval is pending.")
        if not authorized(db, room, run, policy):
            raise HTTPException(409, "Run authorization changed.")
        pending = run["checkpoint"]["pending_tool"]
        if "execution" in pending:
            hooks.call(
                "decide_tool",
                db,
                room,
                pending["execution"],
                actor,
                action == "approve_tool",
            )
        if action == "approve_tool":
            checkpoint = {**run["checkpoint"], "tool_approved": True}
            db.execute(
                "update agent_runs set checkpoint=%s,version=version+1 where room=%s and id=%s",
                (Jsonb(checkpoint), room, rid),
            )
        else:
            note(
                db,
                room,
                run,
                {
                    "kind": "tool_denied",
                    "tool": pending["tool"],
                    "reason": body.message,
                },
            )
            transition(
                db,
                room,
                run,
                "ready",
                pending_tool=None,
                tool_review=False,
                tool_approved=False,
            )
        event(
            db,
            room,
            run["task"],
            actor,
            "agent.tool." + ("approved" if action == "approve_tool" else "rejected"),
            run=str(rid),
            tool=pending["tool"],
            execution=pending.get("execution"),
            **({"reason": body.message[:400]} if body.message else {}),
        )
        return present(load(db, room, rid))
    external = run["settings"].get("runtime") == "external"
    if action in ("pause", "cancel") and state == "running" and external:
        # Taking the fence away works even when the worker cannot be reached.
        close_step(db, room, run, "cancelled", {"reason": f"Run {action} requested."})
        set_task_state(db, room, run, "blocked" if action == "pause" else "waiting")
        transition(
            db,
            room,
            run,
            "paused" if action == "pause" else "cancelled",
            reason=body.message,
        )
    elif action in ("pause", "cancel") and state == "running":
        db.execute(
            "update agent_runs set directive=%s,version=version+1 where room=%s and id=%s",
            (action, room, rid),
        )
        event(
            db,
            room,
            run["task"],
            actor,
            "agent.run.control_requested",
            run=str(rid),
            action=action,
        )
    elif action == "pause" and state in ("ready", "waiting_for_tool"):
        if state == "waiting_for_tool":
            note(
                db,
                room,
                run,
                {
                    "kind": "tool_cancelled",
                    "reason": "Run paused before tool dispatch.",
                },
            )
        set_task_state(db, room, run, "blocked")
        transition(db, room, run, "paused", reason=body.message)
    elif action == "cancel" and state in ACTIVE:
        set_task_state(db, room, run, "waiting")
        transition(db, room, run, "cancelled", reason=body.message)
    elif (
        action == "reconcile"
        and state in ("indeterminate", "cancelled")
        and body.charged_tokens is not None
    ):
        step = db.execute(
            """update agent_run_steps set state='reconciled',charged=%s
               where room=%s and run=%s and state='indeterminate' returning step,route""",
            (body.charged_tokens, room, rid),
        ).fetchone()
        if not step:
            raise HTTPException(409, "No unresolved provider step.")
        reference = f"run:{rid}:{step[0]}"
        ledger.reconcile(
            db,
            room,
            reference,
            run["agent"],
            body.charged_tokens,
            step[1],
            rid,
            step[0],
        )
        if state == "indeterminate":
            transition(db, room, run, "paused", reason="Provider usage reconciled.")
        else:
            note(db, room, run, {"kind": "usage_reconciled", "actor": actor})
    elif action == "accept" and state == "verifying":
        from knowledge.knowledge_index import current_evidence
        from missions.artifact_checks import prerequisites

        contract = task(db, room, run["task"]).get("contract")
        delivered(db, room, run)
        contracts.check(
            db,
            room,
            run,
            actor,
            contract,
            body.without_contract,
            body.message,
            body.confirmed,
        )
        hooks.call("check_acceptance", db, room, run, actor, body)
        planning.require_inputs(db, room, run["task"])

        for reference in run["checkpoint"]["submission"]["evidence"]:
            if current_evidence(db, room, reference["id"]) != (
                reference["version"],
                True,
            ):
                raise HTTPException(
                    409, "Evidence changed. Ask the agent to revise the submission."
                )
        item = task(db, room, run["task"])
        checks = prerequisites(db, room, run["task"], item.get("file_checks", []))
        set_task_state(
            db,
            room,
            run,
            "completed",
            run["checkpoint"]["submission"]["summary"],
            accepted=actor,
        )
        transition(db, room, run, "completed", reviewer=actor, artifact_checks=checks)
    elif (
        action == "retry"
        and state == "failed"
        and run["step_count"] < run["settings"]["max_steps"]
    ):
        if body.message.strip():
            note(
                db,
                room,
                run,
                {"kind": "human_instruction", "author": actor, "text": body.message},
            )
        set_task_state(db, room, run, "waiting")
        transition(db, room, run, "ready", reason="")
    elif action == "approve_cost" and state == "paused":
        if not run["checkpoint"].get("cost_review"):
            raise HTTPException(409, "This run does not wait for a cost approval.")
        set_task_state(db, room, run, "waiting")
        transition(
            db, room, run, "ready", reason="", cost_review=False, cost_approved=actor
        )
    elif (state, action) in (
        ("paused", "resume"),
        ("waiting_for_human", "answer"),
        ("verifying", "revise"),
    ):
        if action != "resume" and not body.message.strip():
            raise HTTPException(422, "Enter a response or revision instruction.")
        if action == "answer":
            db.execute(
                """update work_questions set answer=%s,reviewer=%s
                where room=%s and run=%s and answer is null and not superseded""",
                (body.message, actor, room, rid),
            )
        if body.message.strip():
            note(
                db,
                room,
                run,
                {"kind": "human_instruction", "author": actor, "text": body.message},
            )
        set_task_state(db, room, run, "waiting")
        transition(db, room, run, "ready", reason="")
    else:
        raise HTTPException(409, "That action is unavailable in the current run state.")
    # The transition names whose run it is. This names the person who decided.
    event(
        db,
        room,
        run["task"],
        actor,
        "agent.run.decision",
        run=str(rid),
        action=action,
        **{"from": state},
    )
    return present(load(db, room, rid))


def routes(access, policy):
    router = APIRouter(prefix="/runtime")

    @router.get("/tools")
    def tools(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return [tool.describe(name) for name, tool in tool_catalog.CATALOG.items()]

    @router.get("/runs")
    def list_runs(
        authorization: str = Header(), limit: int = Query(default=30, ge=1, le=100)
    ):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            found = db.execute(
                "select id from agent_runs where room=%s order by created desc,id limit %s",
                (room, limit),
            ).fetchall()
            runs = [present(load(db, room, rid)) for (rid,) in found]
            return noted(db, room, used(db, room, runs))

    @router.get("/runs/{rid}")
    def detail(rid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            run = noted(db, room, used(db, room, [present(load(db, room, rid))]))[0]
            run["changes"] = repositories.load(db, room, rid)
            run["trust"] = {
                "from": trust.origins(db, room, rid),
                "needs_container": trust.blocked(db, room, rid),
            }
            run["steps"] = [
                {
                    "step": number,
                    "state": state,
                    "route": route,
                    "receipt": receipt,
                    "reserved_tokens": reservation,
                    "charged_tokens": charged,
                }
                for number, state, route, receipt, reservation, charged in db.execute(
                    """select step,state,route,receipt,reservation,charged from agent_run_steps
                    where room=%s and run=%s order by step""",
                    (room, rid),
                )
            ]
            run["artifacts"] = artifacts(db, room, rid)
            contract = task(db, room, run["task"]).get("contract")
            run["contract"] = contracts.points(db, room, run, contract)
            return run

    @router.post("/runs", status_code=202)
    def start(body: Start, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return create(db, room, actor, body)

    @router.post("/runs/{rid}/control")
    def update(rid: UUID, body: Control, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return control(db, room, rid, actor, body, policy)

    return router
