"""Each sandbox's own gateway for agents that run in someone else's environment.

A worker credential opens one agent in one sandbox and nothing else. The worker makes
every request itself. A claimed run is an ordinary agent run, held through a fence that
heartbeats renew, so pausing, review, acceptance and history match native agents.
"""

import hashlib
import io
import json
import secrets
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import unquote
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

import access_control as acl
import agent_actions
import agent_memory
import agent_runs as runs
import agent_runtime
import capabilities
import knowledge
import knowledge_index
import ledger
import passkeys
import planning
import repositories
import resources
import rights
import shared_memory
import teamwork
import trust
import workspaces
from access_control import protected
from agent_registry import Tag, check_human

SCHEMA = """
alter table agents add column paused boolean not null default false;
create table gateway_credentials(
 room bigint not null, id uuid not null, agent uuid not null, digest bytea not null unique,
 label text not null, issuer text not null, created timestamptz not null default clock_timestamp(),
 expires timestamptz not null, revoked timestamptz, primary key(room,id),
 foreign key(room,agent) references agents(room,id) on delete cascade);
create index gateway_credential_agent on gateway_credentials(room,agent);
create table gateway_workers(
 room bigint not null, agent uuid not null, instance uuid not null, credential uuid not null,
 runtime text not null, version text not null, details jsonb not null, slots int not null,
 heartbeat timestamptz, connected timestamptz not null default clock_timestamp(),
 connections int not null default 1, primary key(room,agent,instance),
 foreign key(room,agent) references agents(room,id) on delete cascade,
 foreign key(room,credential) references gateway_credentials(room,id) on delete cascade);
create table gateway_requests(
 room bigint not null, agent uuid not null, key text not null, digest text not null,
 response jsonb not null, created timestamptz not null default clock_timestamp(),
 primary key(room,agent,key),
 foreign key(room,agent) references agents(room,id) on delete cascade);
create table run_artifacts(
 room bigint not null, run uuid not null, file text not null, version int not null, sha text not null,
 primary key(room,run,file,version),
 foreign key(room,run) references agent_runs(room,id) on delete cascade,
 foreign key(room,file,version) references versions(room,id,version) on delete cascade);
"""
SHARING = """
alter table gateway_credentials add column share text not null default 'full'
  check(share in ('full','task'));
"""
PROTOCOL = 1
# The task itself, what it builds on and what the agent said before. Nothing about the team.
TASK_ONLY = (
    "task",
    "instructions",
    "completion_criteria",
    "acceptance_contract",
    "required_artifact_checks",
    "required_output_language",
    "dependency_results",
    "recent_checkpoints",
    "messages",
    "review",
    "handover",
    "model_steps_remaining",
)
# Files of earlier runs have no attempt. They count as they did before.
ATTEMPTS = "alter table run_artifacts add column attempt integer;"
LEASE = 90
HEARTBEAT = 20
PROGRESS_EVENTS = 200
MAX_ARTIFACTS = 40
INPUTS = 20 * 1024 * 1024
Short = Annotated[
    str, Field(min_length=1, max_length=200, pattern=r"^[^\x00]*\S[^\x00]*$")
]
LeaseHeader = Annotated[UUID, Header(alias="X-Lease")]
Key = Annotated[str, Field(min_length=8, max_length=100, pattern=r"^[!-~]+$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewCredential(Model):
    label: Short = "Worker"
    share: Literal["full", "task"] = "full"
    hours: int = Field(default=720, ge=1, le=2160)


class Pause(Model):
    paused: bool


class Registration(Model):
    instance: UUID
    protocol: int = Field(default=PROTOCOL, ge=1, le=1000)
    # Names one start of the worker. A later start with the same instance takes over.
    process: UUID | None = None
    runtime: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    version: str = Field(default="", max_length=80, pattern=r"^[^\x00]*$")
    environment: dict[
        Short, Annotated[str, Field(max_length=200, pattern=r"^[^\x00]*$")]
    ] = Field(default_factory=dict, max_length=12)
    capabilities: list[Tag] = Field(default_factory=list, max_length=32)
    slots: int = Field(default=1, ge=1, le=4)


class Held(Model):
    run: UUID
    lease: UUID


class Beat(Model):
    instance: UUID
    process: UUID | None = None
    runs: list[Held] = Field(default_factory=list, max_length=4)


class Claim(Model):
    instance: UUID
    process: UUID | None = None
    key: Key


class Progress(Model):
    note: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")
    # The tool gets this as an argument, so it must not look like an option.
    session: str = Field(
        default="", max_length=100, pattern=r"^([A-Za-z0-9][A-Za-z0-9_-]*)?$"
    )


class Stopped(Model):
    key: Key
    reason: Short
    retry: bool = True


class Usage(Model):
    model: str = Field(default="", max_length=100, pattern=r"^[^\x00]*$")
    input_tokens: int = Field(default=0, ge=0, le=2**40)
    cached_input_tokens: int = Field(default=0, ge=0, le=2**40)
    output_tokens: int = Field(default=0, ge=0, le=2**40)
    cost_usd: float | None = Field(default=None, ge=0, le=1e6, allow_inf_nan=False)
    # Requests to a remote service, for agents that report nothing else.
    requests: int | None = Field(default=None, ge=0, le=1_000_000)


class Pulled(Model):
    url: str = Field(default="", max_length=500, pattern=r"^(https?://\S+)?$")
    error: str = Field(default="", max_length=300)


class NewFinding(Model):
    title: str = Field(max_length=180, pattern=r"\S")
    content: str = Field(max_length=4000, pattern=r"\S")


class Verdict(Model):
    verdict: Literal["supports", "disputes", "inconclusive"]
    confidence: Literal["low", "medium", "high"]
    disagreements: list[Annotated[str, Field(max_length=2000, pattern=r"\S")]] = Field(
        default_factory=list, max_length=8
    )
    checks: list[agent_actions.Check] = Field(default_factory=list, max_length=30)


class Split(Model):
    tasks: list[dict[str, Any]] = Field(min_length=1, max_length=4)
    wait: bool = True


class Ask(Model):
    to: Short
    question: str = Field(max_length=2000, pattern=r"\S")


class HandOff(Model):
    to: Short
    note: str = Field(max_length=2000, pattern=r"\S")
    done: str = Field(default="", max_length=2000)
    remaining: str = Field(default="", max_length=2000)
    warnings: str = Field(default="", max_length=2000)


class Report(Model):
    """What the agent says it did. Every part is checked again before it has an effect."""

    outcome: Literal["submit", "question", "blocked", "delegate", "ask", "handoff"]
    summary: str = Field(max_length=4000, pattern=r"\S")
    limitations: str = Field(default="", max_length=2000)
    evidence: list[str] = Field(default_factory=list, max_length=16)
    findings: list[NewFinding] = Field(default_factory=list, max_length=5)
    verdict: Verdict | None = None
    delegation: Split | None = None
    ask: Ask | None = None
    handoff: HandOff | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=4)
    reviewers: list[Short] = Field(default_factory=list, max_length=3)
    remember: list[agent_actions.NewMemory] = Field(default_factory=list, max_length=5)
    share: list[agent_actions.Contribution] = Field(default_factory=list, max_length=5)
    assess: list[agent_actions.Assessment] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def check_outcome(self):
        needed = {
            "delegate": self.delegation,
            "ask": self.ask,
            "handoff": self.handoff,
        }
        if not needed.get(self.outcome, True):
            raise ValueError(f"The outcome {self.outcome} needs its details.")
        return self


class Spent(Model):
    usage: Usage


class Finish(Model):
    key: Key
    report: Report
    usage: Usage = Field(default_factory=Usage)
    duration_ms: int = Field(default=0, ge=0, le=2**40)


@dataclass(frozen=True)
class Caller:
    db: Any
    room: int
    agent: UUID
    credential: UUID
    share: str = "full"


def live(alias="c"):
    return f"{alias}.revoked is null and {alias}.expires>clock_timestamp()"


def identify(db, digest):
    """The agent and sandbox that a credential opens right now."""
    row = db.execute(
        f"""select c.room,c.agent,c.id,c.share,
          set_config('mesh.actor','agent:'||c.agent,true) from gateway_credentials c
          join rooms r on r.id=c.room and r.security='key' and r.expires>now()
          join agents g on g.room=c.room and g.id=c.agent
          join member_keys k on k.room=g.room and k.name=g.owner and k.expires>now()
        where c.digest=%s and {live()} and g.shared
          and g.config->>'provider'='external' and g.config->'permissions' ? 'task.execute'""",
        (digest,),
    ).fetchone()
    if not row:
        raise HTTPException(401, "This worker credential is not valid.")
    return Caller(db, *row[:4])


def secret(authorization):
    return acl.digest(authorization.removeprefix("Bearer "))


@contextmanager
def entry(store, authorization):
    """Change one agent's work in one sandbox. The credential itself names both."""
    digest = secret(authorization)
    with store.connect() as db:
        db.execute(
            """select 1 from rooms where id=(select room from gateway_credentials
            where digest=%s) for update""",
            (digest,),
        )
        # Revocation may have held the room lock while this request waited.
        yield identify(db, digest)


@contextmanager
def view(store, authorization):
    """Read for one agent from a single snapshot, without the sandbox lock."""
    with store.read_transaction() as db:
        yield identify(db, secret(authorization))


def once(caller, key, kind, body, perform):
    """Answer a repeated request with its first response."""
    digest = hashlib.sha256(
        json.dumps([kind, body], sort_keys=True, default=str).encode()
    ).hexdigest()
    row = caller.db.execute(
        "select digest,response from gateway_requests where room=%s and agent=%s and key=%s",
        (caller.room, caller.agent, key),
    ).fetchone()
    if row:
        if row[0] != digest:
            raise HTTPException(409, "That request key names a different request.")
        return row[1]
    response = jsonable_encoder(perform())
    if response is not None:
        caller.db.execute(
            "insert into gateway_requests(room,agent,key,digest,response) values(%s,%s,%s,%s,%s)",
            (caller.room, caller.agent, key, digest, Jsonb(response)),
        )
    return response


def is_external(run):
    return run["settings"].get("runtime") == "external"


def held(caller, rid, lease):
    run = runs.load(caller.db, caller.room, rid)
    if run["agent"] != caller.agent or not is_external(run):
        raise HTTPException(404, "Agent run unavailable.")
    current = caller.db.execute(
        """select 1 from agent_runs where room=%s and id=%s and state='running' and fence=%s
        and deadline>clock_timestamp()""",
        (caller.room, rid, lease),
    ).fetchone()
    if not current or run["checkpoint"].get("credential") != str(caller.credential):
        raise HTTPException(409, "This run lease is no longer active.")
    return run


def release(db, room, run, reason, retry=True):
    """End an attempt without a result. The run waits for another attempt or fails."""
    runs.close_step(db, room, run, "interrupted", {"reason": reason})
    if not retry or run["step_count"] >= run["settings"]["max_steps"]:
        agent_runtime.block_task(db, room, run, "failed", reason, lost=True)
    else:
        runs.set_task_state(db, room, run, "waiting")
        runs.transition(db, room, run, "ready", reason=reason)
        planning.event(
            db,
            room,
            run["task"],
            "system",
            "agent.run.recovery",
            run=str(run["id"]),
            lost_attempt=run["step_count"],
            left=run["settings"]["max_steps"] - run["step_count"],
            reason=reason,
        )


def exposed(db, room, run):
    """Whether another member's work runs on the owner's computer without their say."""
    held = run["checkpoint"].get("held") or {}
    if held.get("isolation") == "container":
        return False
    # Whose words this attempt got. What somebody writes later reaches only the next one.
    people = held.get("people")
    if people is None:
        people = trust.origins(db, room, run["id"])
    return bool(people) and not {*people}.isdisjoint(
        trust.strangers(db, room, run["agent"])
    )


def authorized(caller, run, policy):
    principal = runs.authorized(caller.db, caller.room, run, policy)
    if principal and run["state"] == "running" and exposed(caller.db, caller.room, run):
        principal = None  # The owner withdrew the exception that let this run start.
    if not principal:
        runs.close_step(
            caller.db,
            caller.room,
            run,
            "cancelled",
            {"reason": "Authorization changed."},
        )
        runs.set_task_state(caller.db, caller.room, run, "waiting")
        runs.transition(
            caller.db,
            caller.room,
            run,
            "cancelled",
            reason="Run authorization changed.",
        )
    return principal


def open_workspace(db, room, run):
    row = db.execute(
        """select id from workspaces where room=%s and task=%s and agent=%s and state='open'
        order by created desc limit 1""",
        (room, run["task"], run["agent"]),
    ).fetchone()
    return workspaces.workspace(db, room, row[0], run["agent"]) if row else None


def same_process(details, process):
    """Refuse a worker after another start of the same instance took its place."""
    if details.get("process") != (str(process) if process else None):
        raise HTTPException(
            410, "Another worker was started with this worker's identity."
        )


def offers(caller, instance, process):
    """This worker and the runs it could take now. Reads only."""
    db, room = caller.db, caller.room
    worker = db.execute(
        """select slots,runtime,version,coalesce(details->'environment'->>'isolation','none'),
          details from gateway_workers where room=%s and agent=%s and instance=%s""",
        (room, caller.agent, instance),
    ).fetchone()
    if not worker:
        raise HTTPException(409, "Register this worker first.")
    same_process(worker[4], process)
    busy = db.execute(
        """select count(*) from agent_runs where room=%s and agent=%s and state='running'
        and checkpoint->>'worker'=%s""",
        (room, caller.agent, str(instance)),
    ).fetchone()[0]
    if busy >= worker[0] or ledger.full(db, room, instance):
        return worker, []
    candidates = db.execute(
        """select a.id from agent_runs a join agents g on g.room=a.room and g.id=a.agent
        join work_tasks t on t.room=a.room and t.key=a.task
        where a.room=%s and a.agent=%s and a.state='ready' and not g.paused
          and a.settings->>'runtime'='external'
          and (%s or coalesce(a.settings->'external'->>'isolated','false')='false')
          and not exists(select 1 from primary_missions h where h.room=a.room and h.halted)
          and (t.revision<>a.task_revision or inputs_ready(a.room,a.task))
        order by (t.body->>'priority')::int desc,a.created,a.id""",
        (room, caller.agent, worker[3] == "container"),
    ).fetchall()
    if worker[3] != "container":
        # Another member's work waits for a worker that holds it in a container.
        candidates = [row for row in candidates if not trust.blocked(db, room, row[0])]
    return worker, candidates


def idle(caller, body):
    """Whether a claim would return nothing. Most claims do, so they take no lock."""
    known = caller.db.execute(
        "select 1 from gateway_requests where room=%s and agent=%s and key=%s",
        (caller.room, caller.agent, body.key),
    ).fetchone()
    return not known and not offers(caller, body.instance, body.process)[1]


def claim(caller, body, policy):
    db, room = caller.db, caller.room
    worker, candidates = offers(caller, body.instance, body.process)
    for (rid,) in candidates:
        run = runs.load(db, room, rid)
        item = runs.task(db, room, run["task"])
        if item["revision"] != run["task_revision"]:
            runs.cancel_for_revision(db, room, run["task"], "Task revision advanced.")
            continue
        principal = authorized(caller, run, policy)
        if not principal:
            continue
        if run["step_count"] >= run["settings"]["max_steps"]:
            agent_runtime.block_task(
                db, room, run, "failed", "Attempt limit reached.", lost=True
            )
            continue
        # Checked first: a task this worker cannot do must not pause or hold anything.
        missing = capabilities.unmet(
            db, room, caller.agent, item.get("requires"), body.instance
        )
        if missing:
            # Named by what the task needs, so two workers give the same reason.
            needs = ", ".join(need["capability"] for need in item["requires"])
            wait_for_budget(
                db,
                room,
                run,
                "Waiting for a worker that offers: " + needs,
                "agent.run.waiting_for_worker",
            )
            continue
        want = attempt_of(run, body.instance, worker)
        if agent_runtime.cost_unapproved(
            db,
            room,
            run,
            "external",
            worker[1],
            {"model": want.model},
            want.stops_itself or "usage.cost" in worker[4].get("capabilities", []),
        ):
            continue
        try:
            ledger.reserve(db, room, want)
        except ledger.Refused as error:
            if error.waiting:
                wait_for_budget(db, room, run, str(error))
            else:
                # A person raises the limit and resumes the run.
                agent_runtime.block_task(db, room, run, "paused", str(error))
            continue
        if agent_runtime.own_task(db, room, run, item):
            return start(caller, body.instance, worker, run, item, principal[7], want)
    return None


def budget_of(want):
    """Dollars for tools that can stop themselves. They get what was reserved for them."""
    amount = want.amount if want.stops_itself else want.left
    return None if amount is None or want.left is None else float(amount)


def attempt_of(run, instance, worker):
    said = worker[4].get("environment") or {}
    model = said.get("model") or ""
    return ledger.Attempt(
        run["agent"],
        worker[1],
        ledger.provider_of("external", worker[1]),
        "" if model == "tool default" else model,
        worker=instance,
        task=run["task"],
        stops_itself=worker[1] == "claude-code",
    )


def wait_for_budget(db, room, run, reason, kind="usage.waiting"):
    """The run stays in the queue. Say so once, not at every look of a worker."""
    if run["checkpoint"].get("waits_for") == reason:
        return
    checkpoint = {**run["checkpoint"], "waits_for": reason}
    db.execute(
        "update agent_runs set checkpoint=%s where room=%s and id=%s",
        (Jsonb(checkpoint), room, run["id"]),
    )
    run["checkpoint"] = checkpoint
    planning.event(
        db,
        room,
        run["task"],
        "system:usage",
        kind,
        run=str(run["id"]),
        reason=reason,
    )


def shared(caller, payload, evidence):
    """What this credential may see. Empty values keep the form that workers expect."""
    if caller.share == "full":
        return payload, evidence
    kept = {
        name: value if name in TASK_ONLY or value is None else type(value)()
        for name, value in payload.items()
    }
    # What the team knows stays with the team, also inside a handover.
    kept["handover"] = {
        key: value for key, value in kept["handover"].items() if key != "memory"
    }
    return kept, []


def start(caller, instance, worker, run, item, config, want):
    db, room = caller.db, caller.room
    apart = worker[3] == "container"
    held = [] if apart else trust.strangers(db, room, run["agent"])
    agent_runtime.receive_messages(db, room, run, config, held)
    payload, evidence, role, _ = agent_runtime.work_packet(db, room, run, item, config)
    payload, evidence = shared(caller, payload, evidence)
    previous = run["checkpoint"]
    session = (
        previous.get("session") if previous.get("worker") == str(instance) else None
    )
    lease, number = uuid4(), run["step_count"] + 1
    # A new attempt returns its own commits, so an earlier diff is never submitted for it.
    db.execute("delete from task_changes where room=%s and run=%s", (room, run["id"]))
    known = {ref["id"]: ref for ref in [*previous.get("evidence", []), *evidence]}
    runs.transition(
        db,
        room,
        run,
        "running",
        worker=str(instance),
        credential=str(caller.credential),
        session=session,
        evidence=list(known.values())[-24:],
        reason="",
        progress=None,
        waits_for=None,
        held={
            "isolation": worker[3],
            "people": trust.origins(db, room, run["id"]),
        },
        trace={
            "attempt": number,
            "runtime": worker[1],
            "version": worker[2],
            "worker": str(instance),
            "isolation": worker[3],
            "model": want.model or None,
        },
    )
    runs.provided(
        db,
        room,
        run,
        number,
        payload,
        evidence,
        [name for name, value in payload.items() if value],
    )
    db.execute(
        """update agent_runs set fence=%s,step_count=%s,
            deadline=clock_timestamp()+%s*interval '1 second' where room=%s and id=%s""",
        (lease, number, LEASE, room, run["id"]),
    )
    db.execute(
        """insert into agent_run_steps(room,run,step,state,route,reservation)
        values(%s,%s,%s,'running',%s,0)""",
        (
            room,
            run["id"],
            number,
            Jsonb(
                {
                    "provider": "external",
                    "agent_revision": run["agent_revision"],
                    "runtime": worker[1],
                    "version": worker[2],
                    "worker": str(instance),
                    "isolation": worker[3],
                }
            ),
        ),
    )
    agent_memory.used(db, room, run, payload["memory"])
    shared_memory.used(db, room, run, payload["shared_memory"])
    ledger.begin(
        db,
        room,
        want,
        reference=f"run:{run['id']}:{number}",
        run=run["id"],
        step=number,
        lease=lease,
    )
    desk = open_workspace(db, room, run)
    return {
        "run": run["id"],
        "lease": lease,
        "task": run["task"],
        "attempt": number,
        "session": session,
        "lease_seconds": LEASE,
        "policy": run["settings"]["external"],
        "budget_usd": budget_of(want),
        # What the worker must keep to itself. The server ends an attempt over its time.
        "limits": {"seconds": want.seconds, "requests": want.requests},
        "publish_findings": run["settings"]["publish_findings"],
        "permissions": sorted(config["permissions"]),
        "share": caller.share,
        "role": {"name": role[0], "instructions": role[1]} if role else None,
        "instructions": list(
            dict.fromkeys(
                text
                for text in (
                    config["instructions"],
                    config["rules"],
                    run["settings"]["instructions"],
                )
                if text
            )
        ),
        "context": payload,
        "review": payload["review"] is not None,
        "answering": teamwork.question(db, room, run["task"]) is not None,
        "inputs": [name for name, _ in sources(payload)],
        "workspace": {
            "id": desk["id"],
            "revision": desk["head"],
            "profile": desk["profile"],
            "review_note": desk["note"],
        }
        if desk
        else None,
    }


def sources(payload):
    """Work that this task builds on or reviews, by task key."""
    found = [(item["task"], item) for item in payload["dependency_results"]]
    if payload["review"]:
        found.append((payload["review"]["task"], payload["review"]))
    if payload.get("handover", {}).get("files"):
        found.append((payload["handover"]["folder"], payload["handover"]))
    return [
        (name, item)
        for name, item in found
        if item.get("files") or item.get("workspace") or item.get("truncated")
    ]


def pack(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files:
            archive.writestr(path, content)
    return output.getvalue()


def read_inputs(caller, rid, lease):
    """The files and code of earlier tasks, in a folder per task."""
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    config = db.execute(
        "select config from agents where room=%s and id=%s", (room, caller.agent)
    ).fetchone()[0]
    item = runs.task(db, room, run["task"])
    payload = agent_runtime.work_packet(db, room, run, item, config)[0]
    files: list[tuple[str, bytes]] = []
    size, omitted = 0, []

    def add(path, content):
        nonlocal size
        if size + len(content) > INPUTS:
            omitted.append(path)
            return
        size += len(content)
        files.append((path, content))

    for name, source in sources(payload):
        if source.get("truncated"):
            full, revision = db.execute(
                "select result,revision from work_tasks where room=%s and key=%s",
                (room, name),
            ).fetchone()
            if revision == source["revision"]:
                add(f"{name}/result.md", full.encode())
        for file in source.get("files") or []:
            row = db.execute(
                """select v.content from versions v join files f using(room,id)
                where v.room=%s and v.id=%s and v.version=%s and not f.restricted""",
                (room, file["file"], file["version"]),
            ).fetchone()
            if row:
                add(f"{name}/files/{file['name']}", bytes(row[0]))
        if source.get("workspace"):
            tree = workspaces.workspace(db, room, UUID(source["workspace"]["id"]))[
                "tree"
            ]
            content = workspaces.blobs(db, room, tree.values())
            for path, sha in sorted(tree.items()):
                add(f"{name}/code/{path}", content[sha])
    if omitted:
        files.append(("OMITTED.txt", "\n".join(omitted).encode()))
    return files


def publish_findings(caller, run, principal, policy, findings):
    db, room = caller.db, caller.room
    if not findings:
        return []
    if (
        not run["settings"]["publish_findings"]
        or "knowledge.publish" not in principal[7]["permissions"]
        or not policy.check(principal[:4], "studio.write", room)
    ):
        runs.note(
            db,
            room,
            run,
            {
                "kind": "finding_rejected",
                "reason": "This run may not publish findings.",
            },
        )
        return []
    published = []
    for item in findings:
        eid = uuid4()
        entry_ = knowledge.Entry(
            title=item.title, content=item.content, visibility="sandbox"
        )
        db.execute(
            "insert into knowledge_entries(room,id,owner,visibility) values(%s,%s,%s,'sandbox')",
            (room, eid, run["actor"]),
        )
        knowledge.publish(db, room, run["actor"], eid, 1, "sandbox", entry_)
        runs.note(
            db, room, run, {"kind": "finding", "id": str(eid), "title": item.title}
        )
        planning.event(
            db,
            room,
            run["task"],
            f"agent:{run['agent']}",
            "agent.knowledge.published",
            run=str(run["id"]),
            entry=str(eid),
        )
        published.append({"id": str(eid), "version": 1})
    return published


def usable_evidence(db, room, run, cited, extra):
    """Keep only citations the agent was shown that are still current."""
    seen = {ref["id"]: ref["version"] for ref in run["checkpoint"].get("evidence", [])}
    chosen = [
        eid
        for eid in dict.fromkeys(cited)
        if eid in seen
        and knowledge_index.current_evidence(db, room, eid) == (seen[eid], True)
    ]
    if len(chosen) < len(set(cited)):
        runs.note(
            db,
            room,
            run,
            {"kind": "evidence_dropped", "reason": "Unknown or outdated citations."},
        )
    return [UUID(eid) for eid in [*(ref["id"] for ref in extra), *chosen][:8]]


def artifacts(db, room, rid):
    """The files that a result consists of, each once in its latest version.

    An attempt that was lost or stopped may have returned files before it ended. They
    stay in the sandbox, and are part of a result only when a later attempt returns them.
    """
    return [
        {"file": file, "version": version, "name": name, "sha256": sha}
        for file, version, name, sha in db.execute(
            """select distinct on (f.name,a.file) a.file,a.version,f.name,a.sha
            from run_artifacts a join files f on f.room=a.room and f.id=a.file
            left join agent_run_steps s on s.room=a.room and s.run=a.run and s.step=a.attempt
            where a.room=%s and a.run=%s
              and (a.attempt is null or s.state in ('running','completed'))
            order by f.name,a.file,a.attempt desc nulls last,a.version desc""",
            (room, rid),
        )
    ]


def finish(caller, rid, lease, body, policy):
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    ledger.settle(db, room, caller.agent, lease, body.usage.model_dump())
    principal = authorized(caller, run, policy)
    if not principal:
        return {"state": "cancelled"}
    report = body.report
    agent_actions.document(report.model_dump_json())
    receipt = {**body.usage.model_dump(), "latency_ms": body.duration_ms}
    runs.close_step(db, room, run, "completed", receipt)
    refs = publish_findings(caller, run, principal, policy, report.findings)
    for number, message in enumerate(report.messages):
        tell(caller, run, principal, message, number)
    agent_memory.remember(db, room, run, principal[7], report.remember)
    shared_memory.contribute(db, room, run, principal[7], report.share, report.assess)
    if report.outcome in ("ask", "handoff"):
        cooperate(caller, run, principal, report)
    elif report.outcome == "blocked":
        agent_runtime.block_task(db, room, run, "failed", report.summary)
    elif report.outcome == "question":
        agent_runtime.ask_person(
            db,
            room,
            run,
            agent_actions.Question(action="question", question=report.summary),
        )
    elif report.outcome == "delegate":
        subtasks = agent_actions.Delegate(
            action="delegate",
            rationale=report.summary,
            tasks=report.delegation.tasks,
            wait=report.delegation.wait,
        )
        agent_runtime.cooperate(
            db, room, run, principal, subtasks, agent_runtime.delegate
        )
    elif teamwork.packet(db, room, run["task"]):
        if not report.verdict:
            raise HTTPException(422, "A review needs a verdict.")
        teamwork.record_verdict(
            db,
            room,
            run,
            agent_actions.Review(
                action="review",
                findings=report.summary,
                limitations=report.limitations,
                **report.verdict.model_dump(),
            ),
        )
    else:
        cited = usable_evidence(db, room, run, report.evidence, refs)
        desk = open_workspace(db, room, run)
        agent_runtime.submit(
            db,
            room,
            run,
            agent_actions.Submit(
                action="submit",
                summary=report.summary,
                evidence=cited,
                limitations=report.limitations,
            ),
            refs,
            artifacts=artifacts(db, room, rid),
            workspace={"id": str(desk["id"]), "revision": desk["head"]}
            if desk
            else None,
            changes=repositories.summary(db, room, rid),
        )
        for reviewer in dict.fromkeys(report.reviewers):
            ask_reviewer(caller, run, principal, reviewer)
    return {"state": run["state"]}


def tell(caller, run, principal, message, number):
    """Send one message from the report. A refusal is recorded and changes nothing else."""
    db, room = caller.db, caller.room
    try:
        with db.transaction():
            action = agent_actions.Message(**{**message, "action": "message"})
            note = agent_runtime.send_message(
                db, room, run, principal, action, position=f":{number}"
            )
    except (ValueError, HTTPException) as error:
        reason = agent_runtime.problem(error)[:400]
        note = {"kind": "message_rejected", "reason": reason}
    runs.note(db, room, run, note)


def cooperate(caller, run, principal, report):
    """Ask a teammate or hand the task over. A refused request returns to the agent."""
    apply = (
        agent_runtime.ask_agent if report.outcome == "ask" else agent_runtime.hand_off
    )
    action: Any
    try:
        if report.outcome == "ask":
            action = agent_actions.AskAgent(
                action="ask_agent", **report.ask.model_dump()
            )
        else:
            action = agent_actions.HandOff(
                action="hand_off", **report.handoff.model_dump()
            )
    except ValueError as error:
        reason = agent_runtime.problem(error)[:400]
        note = {"kind": f"{report.outcome}_rejected", "reason": reason}
        runs.note(caller.db, caller.room, run, note)
        runs.transition(caller.db, caller.room, run, "ready")
        return
    agent_runtime.cooperate(caller.db, caller.room, run, principal, action, apply)


def ask_reviewer(caller, run, principal, reviewer):
    """Queue an independent check of the submitted result. A refusal is only recorded."""
    db, room = caller.db, caller.room
    submission = run["checkpoint"]["submission"]
    try:
        if "agent.message" not in principal[7]["permissions"]:
            raise ValueError("Requesting a review needs the agent.message permission.")
        with db.transaction():
            rid, key = teamwork.request_review(
                db,
                room,
                run,
                UUID(reviewer),
                submission["summary"],
                submission["evidence"],
                f"agent:{caller.agent}",
                teamwork.delivery(submission),
            )
        note = {"kind": "review_requested", "id": str(rid), "task": key}
        if teamwork.authorized_team(db, room, run, reviewer):
            teamwork.dispatch(db, room, run, key, UUID(reviewer))
    except (ValueError, HTTPException) as error:
        note = {
            "kind": "request_review_rejected",
            "reason": agent_runtime.problem(error)[:400],
        }
    runs.note(db, room, run, note)


def register(caller, body):
    db, room = caller.db, caller.room
    if body.protocol != PROTOCOL:
        raise HTTPException(
            426, f"This server speaks version {PROTOCOL} of the worker protocol."
        )
    process = str(body.process) if body.process else None
    returning = db.execute(
        """select details->>'process',
          coalesce(heartbeat>clock_timestamp()-%s*interval '1 second',false)
        from gateway_workers where room=%s and agent=%s and instance=%s""",
        (2 * HEARTBEAT, room, caller.agent, body.instance),
    ).fetchone()
    same = bool(returning and process and returning[0] == process)
    if (
        not returning
        and db.execute(
            "select count(*) from gateway_workers where room=%s and agent=%s",
            (room, caller.agent),
        ).fetchone()[0]
        >= 20
    ):
        db.execute(
            """delete from gateway_workers where room=%s and agent=%s and instance=(
              select instance from gateway_workers where room=%s and agent=%s
              order by heartbeat nulls first limit 1)""",
            (room, caller.agent, room, caller.agent),
        )
    db.execute(
        """insert into gateway_workers(room,agent,instance,credential,runtime,version,details,slots,heartbeat)
        values(%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())
        on conflict(room,agent,instance) do update set credential=excluded.credential,
          runtime=excluded.runtime,version=excluded.version,details=excluded.details,
          slots=excluded.slots,heartbeat=excluded.heartbeat,connected=clock_timestamp(),
          connections=gateway_workers.connections+1""",
        (
            room,
            caller.agent,
            body.instance,
            caller.credential,
            body.runtime,
            body.version,
            Jsonb(
                {
                    "environment": body.environment,
                    "capabilities": body.capabilities,
                    "process": process,
                }
            ),
            body.slots,
        ),
    )
    # A worker that starts no longer holds what it ran before. One that only repeats its
    # registration does.
    released = []
    for (rid,) in db.execute(
        """select id from agent_runs where room=%s and agent=%s and state='running'
        and settings->>'runtime'='external' and checkpoint->>'worker'=%s and not %s""",
        (room, caller.agent, str(body.instance), same),
    ).fetchall():
        release(db, room, runs.load(db, room, rid), "The worker restarted.")
        released.append(rid)
    name, config = db.execute(
        "select name,config from agents where room=%s and id=%s", (room, caller.agent)
    ).fetchone()
    worker_event(
        db,
        room,
        caller.agent,
        "agent.worker.reconnected" if returning else "agent.worker.connected",
        runtime=body.runtime,
        instance=str(body.instance),
        released=[str(rid) for rid in released],
        # It was connected a moment ago, so an earlier process may still be alive.
        replaced=bool(returning and returning[1] and not same),
    )
    return {
        "agent": {
            "id": caller.agent,
            "name": name,
            "capabilities": config["capabilities"],
            "permissions": sorted(config["permissions"]),
        },
        "protocol": PROTOCOL,
        "share": caller.share,
        "heartbeat_seconds": HEARTBEAT,
        "lease_seconds": LEASE,
        # What this server takes beyond version 1. A worker sends it only if named here.
        "accepts": ["usage.requests", "repository.changes", "repository.pulls"],
        "released": released,
    }


def worker_event(db, room, agent, kind, **payload):
    if db.execute("select 1 from primary_missions where room=%s", (room,)).fetchone():
        planning.event(
            db, room, None, f"agent:{agent}", kind, agent=str(agent), **payload
        )


def beat(caller, body, *, alone=False):
    """Renew the held runs. Alone means without the sandbox lock, see `renew`."""
    db, room = caller.db, caller.room
    known = db.execute(
        """update gateway_workers set heartbeat=clock_timestamp() where room=%s and agent=%s
        and instance=%s and credential=%s returning details""",
        (room, caller.agent, body.instance, caller.credential),
    ).fetchone()
    if not known:
        raise HTTPException(409, "Register this worker first.")
    same_process(known[0], body.process)
    if known[0].get("missed"):
        if alone:
            raise Contended
        db.execute(
            """update gateway_workers set details=details-'missed'
            where room=%s and agent=%s and instance=%s""",
            (room, caller.agent, body.instance),
        )
        worker_event(
            db, room, caller.agent, "agent.worker.returned", instance=str(body.instance)
        )
    if not alone:
        rights.expire(db, room)
    halted = db.execute(
        "select 1 from primary_missions where room=%s and halted", (room,)
    ).fetchone()
    if halted and body.runs and alone:
        raise Contended
    answer = []
    for item in body.runs:
        reason = ""
        try:
            if alone:
                # Hold the run and its lease as they are now, or give up at once.
                db.execute(
                    """select 1 from agent_runs where room=%s and id=%s
                    for no key update nowait""",
                    (room, item.run),
                )
            run = held(caller, item.run, item.lease)
            if halted:
                release(db, room, run, "The mission was stopped.")
                reason = "The mission was stopped."
            elif exposed(db, room, run):
                if alone:
                    raise Contended
                reason = "The owner no longer allows this without a container."
                release(db, room, run, reason)
            elif out_of_time(db, room, item.lease):
                if alone:
                    raise Contended
                reason = "The time that its limit allows is used up."
                release(db, room, run, reason, retry=False)
            else:
                if alone:
                    db.execute(
                        """select 1 from work_leases where room=%s and task=%s and token=%s
                        for no key update nowait""",
                        (room, run["task"], run["work_token"]),
                    )
                db.execute(
                    """update agent_runs set deadline=clock_timestamp()+%s*interval '1 second'
                    where room=%s and id=%s""",
                    (LEASE, room, item.run),
                )
                db.execute(
                    """update work_leases set expires=clock_timestamp()+interval '180 seconds'
                    where room=%s and task=%s and token=%s""",
                    (room, run["task"], run["work_token"]),
                )
        except HTTPException as error:
            reason = str(error.detail)
        answer.append({"run": item.run, "continue": not reason, "reason": reason})
        # Only with the sandbox lock, so that two runs never get the same seconds.
        if not reason and ledger.wants_more(db, room, item.lease):
            if alone:
                raise Contended
            more = ledger.extend(db, room, item.lease)
            if more:
                answer[-1]["seconds"] = more
    return {"runs": answer}


def out_of_time(db, room, lease):
    return db.execute(
        """select 1 from usage_records where room=%s and lease=%s
        and created+most_seconds*interval '1 second'<clock_timestamp()""",
        (room, lease),
    ).fetchone()


class Contended(Exception):
    """A heartbeat met a change in progress and needs the sandbox lock."""


def renew(store, authorization, body):
    """Answer a heartbeat without waiting for unrelated work in the sandbox.

    A change that holds the sandbox lock may lock a run and its lease in any order. This
    path therefore waits for neither. When one is taken, it starts again with the lock.
    """
    try:
        with store.connect() as db:
            return beat(identify(db, secret(authorization)), body, alone=True)
    except (Contended, psycopg.errors.LockNotAvailable):
        with entry(store, authorization) as caller:
            return beat(caller, body)


def refused_report(store, authorization, rid, lease):
    """Keep a trace of a result that came after its attempt ended. One per attempt."""
    with entry(store, authorization) as caller:
        row = caller.db.execute(
            """select r.task,u.step from usage_records u
            join agent_runs r on r.room=u.room and r.id=u.run
            where u.room=%s and u.agent=%s and u.lease=%s and u.run=%s
              and not exists(select 1 from work_events e where e.room=u.room
                and e.task=r.task and e.kind='agent.report.refused'
                and e.payload->>'lease'=u.lease::text)""",
            (caller.room, caller.agent, lease, rid),
        ).fetchone()
        if row:
            planning.event(
                caller.db,
                caller.room,
                row[0],
                f"agent:{caller.agent}",
                "agent.report.refused",
                run=str(rid),
                attempt=row[1],
                lease=str(lease),
                reason="The attempt had already ended.",
            )


def progress(caller, rid, lease, body):
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    changes: dict[str, Any] = {}
    if body.session:
        changes["session"] = body.session
    if body.note.strip():
        changes["progress"] = body.note.strip()
    # The version stays the same, so a person's pending decision is not refused.
    db.execute(
        "update agent_runs set checkpoint=checkpoint||%s where room=%s and id=%s",
        (Jsonb(changes), room, rid),
    )
    if (
        body.note.strip()
        and db.execute(
            """select count(*) from work_events where room=%s and task=%s
            and kind='agent.run.progress' and payload->>'run'=%s""",
            (room, run["task"], str(rid)),
        ).fetchone()[0]
        < PROGRESS_EVENTS
    ):
        planning.event(
            db,
            room,
            run["task"],
            f"agent:{caller.agent}",
            "agent.run.progress",
            run=str(rid),
            note=body.note.strip(),
        )
    return {"recorded": True}


def save_artifact(caller, rid, lease, filename, data, policy):
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    principal = authorized(caller, run, policy)
    if not principal:
        return None
    if not policy.check(principal[:4], "resource.write", room):
        raise HTTPException(403, "This run may not add files.")
    sha = hashlib.sha256(data).hexdigest()
    row = db.execute(
        """update run_artifacts a set attempt=%s from files f
        where f.room=a.room and f.id=a.file and a.room=%s and a.run=%s and f.name=%s
          and a.sha=%s returning a.file,a.version""",
        (run["step_count"], room, rid, filename, sha),
    ).fetchone()
    if row:
        # Repeated after a lost answer, or returned again by a later attempt.
        return {"file": row[0], "version": row[1], "name": filename, "sha256": sha}
    if len(artifacts(db, room, rid)) >= MAX_ARTIFACTS:
        raise HTTPException(413, "This run already returned its limit of files.")
    author = f"agent:{caller.agent}"
    item = resources.append(db, room, author, filename, data)
    db.execute(
        "insert into run_artifacts values(%s,%s,%s,%s,%s,%s)",
        (room, rid, item["id"], item["version"], sha, run["step_count"]),
    )
    planning.event(
        db,
        room,
        run["task"],
        author,
        "agent.artifact.added",
        run=str(rid),
        file=item["id"],
        version=item["version"],
        name=filename,
    )
    return {
        "file": item["id"],
        "version": item["version"],
        "name": filename,
        "sha256": sha,
    }


def read_workspace(caller, rid, lease):
    run = held(caller, rid, lease)
    desk = open_workspace(caller.db, caller.room, run)
    if not desk:
        raise HTTPException(404, "This run has no workspace.")
    content = workspaces.blobs(caller.db, caller.room, desk["tree"].values())
    files = [(path, content[sha]) for path, sha in sorted(desk["tree"].items())]
    return files, desk["head"]


def write_workspace(caller, rid, lease, base, files, tree, policy):
    """Store the whole returned tree as one revision, so a change is never half applied."""
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    principal = authorized(caller, run, policy)
    if not principal:
        return None
    if run["settings"]["external"]["access"] != "write" or not policy.check(
        principal[:4], "code.write", room
    ):
        raise HTTPException(403, "This run may only read its workspace.")
    desk = open_workspace(db, room, run)
    if not desk:
        raise HTTPException(404, "This run has no workspace.")
    if tree == desk["tree"]:
        return {"revision": desk["head"], "digest": desk["digest"], "changed": False}
    if desk["head"] != base:
        raise HTTPException(409, "The workspace changed while the agent was working.")
    changed = [
        files[path] for path, sha in tree.items() if sha != desk["tree"].get(path)
    ]
    workspaces.store_blobs(db, room, changed)
    return {
        **workspaces.revise(
            db,
            room,
            desk,
            tree,
            f"agent:{caller.agent}",
            f"Attempt {run['step_count']} of {run['task']}",
        ),
        "changed": True,
    }


def save_changes(caller, rid, lease, body, policy):
    db, room = caller.db, caller.room
    run = held(caller, rid, lease)
    principal = authorized(caller, run, policy)
    if not principal:
        return None
    if run["settings"]["external"]["access"] != "write" or not policy.check(
        principal[:4], "code.write", room
    ):
        raise HTTPException(403, "This run may not change code.")
    if open_workspace(db, room, run):
        raise HTTPException(409, "This task uses a workspace of the sandbox.")
    repositories.save(db, room, rid, body)
    return {"head": body.head}


def reap(store):
    """Return runs whose worker stopped answering to the queue."""
    with store.connect() as db:
        row = db.execute(
            """select r.id,a.id from agent_runs a join rooms r on r.id=a.room
            where a.state='running' and a.settings->>'runtime'='external'
              and a.deadline<=clock_timestamp()
            order by a.deadline limit 1 for update of r skip locked"""
        ).fetchone()
        if not row:
            return False
        run = runs.load(db, *row)
        if run["state"] != "running" or db.execute(
            "select deadline>clock_timestamp() from agent_runs where room=%s and id=%s",
            row,
        ).fetchone() != (False,):
            return False
        release(db, row[0], run, "The worker stopped responding.")
        return True


SILENT = 120


def missed(store):
    """Record once that a worker stopped answering. Its next sign of life ends that."""
    with store.connect() as db:
        row = db.execute(
            """select r.id,w.agent,w.instance from gateway_workers w join rooms r on r.id=w.room
            where w.heartbeat<clock_timestamp()-%s*interval '1 second'
              and not w.details ? 'missed' order by w.heartbeat limit 1
            for update of r skip locked""",
            (SILENT,),
        ).fetchone()
        if not row:
            return False
        room, agent, instance = row
        seen = db.execute(
            """update gateway_workers set details=details||'{"missed":true}'
            where room=%s and agent=%s and instance=%s and not details ? 'missed'
              and heartbeat<clock_timestamp()-%s*interval '1 second'
            returning runtime,heartbeat""",
            (*row, SILENT),
        ).fetchone()
        if not seen:
            return False
        held = db.execute(
            """select id from agent_runs where room=%s and agent=%s and state='running'
            and checkpoint->>'worker'=%s""",
            (room, agent, str(instance)),
        ).fetchall()
        planning.event(
            db,
            room,
            None,
            "system",
            "agent.worker.disconnected",
            agent=str(agent),
            instance=str(instance),
            runtime=seen[0],
            seen=seen[1].isoformat(),
            runs=[str(rid) for (rid,) in held],
        )
        return True


def overview(db, room, agent=None):
    """Connection state for this sandbox only. Credentials are never returned."""
    result = []
    for aid, name, owner, paused in db.execute(
        """select id,name,owner,paused from agents where room=%s and config->>'provider'='external'
        and (%s::uuid is null or id=%s) order by name,id""",
        (room, agent, agent),
    ).fetchall():
        result.append(
            {
                "agent": aid,
                "name": name,
                "owner": owner,
                "paused": paused,
                # Members whose tasks may run without a container, and who else there is.
                "trusted": trust.allowed(db, room, aid),
                "members": [
                    row[0]
                    for row in db.execute(
                        "select name from assignments where room=%s and human and name<>%s order by name",
                        (room, owner),
                    ).fetchall()
                ],
                "credentials": [
                    dict(
                        zip(
                            ("id", "label", "share", "created", "expires", "active"),
                            row,
                        )
                    )
                    for row in db.execute(
                        f"""select c.id,c.label,c.share,c.created,c.expires,{live()} from gateway_credentials c
                        where c.room=%s and c.agent=%s order by c.created desc limit 20""",
                        (room, aid),
                    )
                ],
                "workers": [
                    {
                        "instance": row[0],
                        "runtime": row[1],
                        "version": row[2],
                        **row[3],
                        "slots": row[4],
                        "heartbeat": row[5],
                        "connected_since": row[6],
                        "connections": row[7],
                        "online": row[8],
                    }
                    for row in db.execute(
                        f"""select w.instance,w.runtime,w.version,w.details-'process',w.slots,w.heartbeat,
                            w.connected,w.connections,
                            {live()} and w.heartbeat>clock_timestamp()-interval '45 seconds'
                        from gateway_workers w join gateway_credentials c
                          on c.room=w.room and c.id=w.credential
                        where w.room=%s and w.agent=%s order by w.heartbeat desc nulls last""",
                        (room, aid),
                    )
                ],
            }
        )
    return result


def revoke(db, room, agent, credential=None):
    ended = [
        row[0]
        for row in db.execute(
            """update gateway_credentials set revoked=clock_timestamp() where room=%s and agent=%s
            and revoked is null and (%s::uuid is null or id=%s) returning id""",
            (room, agent, credential, credential),
        )
    ]
    for (rid,) in db.execute(
        """select id from agent_runs where room=%s and agent=%s and state='running'
        and settings->>'runtime'='external' and checkpoint->>'credential'=any(%s)""",
        (room, agent, [str(cid) for cid in ended]),
    ).fetchall():
        release(db, room, runs.load(db, room, rid), "The worker's access was revoked.")
    return ended


async def body_of(request, limit):
    data = bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data) > limit:
            raise HTTPException(413, "Uploads are limited to 5 MiB.")
    return bytes(data)


def operation(purpose, request, model=None, **values):
    body = {"schema": model.model_json_schema()} if model else {}
    return {"purpose": purpose, "request": request, **body, **values}


CONTRACT = {
    "protocol": PROTOCOL,
    "identity": "Authorization: Bearer <worker credential>, for one agent in one sandbox",
    "lease": "X-Lease: <lease of the claimed run>, on every request about a run",
    "heartbeat_seconds": HEARTBEAT,
    "lease_seconds": LEASE,
    "base": "/gateway/worker/",
    "operations": {
        "register": operation(
            "Connect or reconnect, and say what this worker can do.",
            "POST register",
            Registration,
        ),
        "keep_alive": operation(
            "Renew leases. A run with continue false must stop now.",
            "POST heartbeat",
            Beat,
        ),
        "claim": operation(
            "Take the next run with its task and context, or null.", "POST claim", Claim
        ),
        "inputs": operation(
            "Files and code of earlier tasks, as a zip.", "GET runs/{run}/inputs"
        ),
        "read_code": operation(
            "The assigned code, as a zip. X-Revision names it.",
            "GET runs/{run}/workspace",
        ),
        "return_code": operation(
            "The whole changed code, as a zip. X-Base names its revision.",
            "PUT runs/{run}/workspace",
        ),
        "return_commits": operation(
            "Commits and a diff from the owner's Git repository, for review.",
            "PUT runs/{run}/changes",
            repositories.Changes,
        ),
        "accepted_changes": operation(
            "Accepted changes that wait for a draft pull request.", "GET pulls"
        ),
        "pulled": operation(
            "The address of the pull request, or why there is none.",
            "POST pulls/{run}",
            Pulled,
        ),
        "return_file": operation(
            "One result file. X-Filename names it.", "PUT runs/{run}/artifacts"
        ),
        "progress": operation(
            "A short note for people.", "POST runs/{run}/progress", Progress
        ),
        "usage": operation(
            "What the attempt used, once.", "POST runs/{run}/usage", Spent
        ),
        "finish": operation(
            "The report: a result, a question, a block, a split, a question to a teammate "
            "or a handover. A reviewer adds a verdict. A person decides on results.",
            "POST runs/{run}/finish",
            Finish,
        ),
        "give_back": operation(
            "End the attempt without a report.", "POST runs/{run}/stop", Stopped
        ),
    },
}


def new_credential(db, room, agent, actor, body):
    """A key for one worker of an external agent. It is shown to its owner only once."""
    token, cid = "cmw_" + secrets.token_urlsafe(32), uuid4()
    expires = db.execute(
        """insert into gateway_credentials(room,id,agent,digest,label,issuer,share,expires)
        select id,%s,%s,%s,%s,%s,%s,least(expires,now()+%s*interval '1 hour')
        from rooms where id=%s returning expires""",
        (
            cid,
            agent,
            acl.digest(token),
            body.label,
            actor,
            body.share,
            body.hours,
            room,
        ),
    ).fetchone()[0]
    worker_event(
        db,
        room,
        agent,
        "agent.credential.issued",
        credential=str(cid),
        share=body.share,
    )
    return {"id": cid, "token": token, "expires": expires}


def routes(access, store, policy):
    router = APIRouter(prefix="/gateway")

    def manageable(db, room, agent):
        row = db.execute(
            """select owner,shared from agents where room=%s and id=%s
            and config->>'provider'='external'""",
            (room, agent),
        ).fetchone()
        if not row:
            raise HTTPException(404, "External agent unavailable.")
        return row

    def confirm(rid, lease, authorization):
        """Check the lease before a body is read or unpacked. The change checks again."""
        with view(store, authorization) as caller:
            held(caller, rid, lease)

    @router.get("")
    def state(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return overview(db, room)

    @router.post("/agents/{agent}/credentials", status_code=201)
    def issue(agent: UUID, body: NewCredential, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            check_human(db, room, actor)
            owner, shared = manageable(db, room, agent)
            if owner != actor:
                raise HTTPException(403, "Only the agent's owner can connect a worker.")
            if not shared:
                raise HTTPException(409, "Share this agent with the sandbox first.")
            passkeys.require_here(db, room, actor, authorization)
            if (
                db.execute(
                    f"select count(*) from gateway_credentials c where room=%s and agent=%s and {live()}",
                    (room, agent),
                ).fetchone()[0]
                >= 10
            ):
                raise HTTPException(409, "Revoke an unused credential first.")
            return new_credential(db, room, agent, actor, body)

    @router.delete("/agents/{agent}/credentials/{credential}")
    def withdraw(agent: UUID, credential: UUID, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            manageable(db, room, agent)
            if not revoke(db, room, agent, credential):
                raise HTTPException(404, "No active credential found.")
            worker_event(
                db, room, agent, "agent.credential.revoked", credential=str(credential)
            )
            return {"revoked": True}

    def own(db, room, agent, actor, authorization):
        """Only the owner decides what may run on their computer."""
        check_human(db, room, actor)
        if manageable(db, room, agent)[0] != actor:
            raise HTTPException(403, "Only the agent's owner decides this.")
        passkeys.require_here(db, room, actor, authorization)

    @router.put("/agents/{agent}/trust/{member}")
    def trust_member(agent: UUID, member: str, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            own(db, room, agent, actor, authorization)
            if not trust.allow(db, room, agent, member, actor):
                raise HTTPException(404, "Name another person of this sandbox.")
            worker_event(
                db, room, agent, "agent.trust.granted", member=member, by=actor
            )
            return {"trusted": trust.allowed(db, room, agent)}

    @router.delete("/agents/{agent}/trust/{member}")
    def distrust_member(agent: UUID, member: str, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            own(db, room, agent, actor, authorization)
            if trust.withdraw(db, room, agent, member):
                worker_event(
                    db, room, agent, "agent.trust.withdrawn", member=member, by=actor
                )
            return {"trusted": trust.allowed(db, room, agent)}

    @router.put("/agents/{agent}/pause")
    def pause(agent: UUID, body: Pause, authorization: str = Header()):
        """Give the agent no further work. A run in progress keeps its own controls."""
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            if not db.execute(
                "update agents set paused=%s where room=%s and id=%s and shared returning id",
                (body.paused, room, agent),
            ).fetchone():
                raise HTTPException(404, "Agent unavailable.")
            worker_event(
                db, room, agent, "agent.paused" if body.paused else "agent.resumed"
            )
            return {"paused": body.paused}

    @router.get("/worker/contract")
    def worker_contract(authorization: str = Header()):
        """How any program can be an agent here, for the program itself."""
        with view(store, authorization):
            return CONTRACT

    @router.post("/worker/register")
    def worker_register(body: Registration, authorization: str = Header()):
        with entry(store, authorization) as caller:
            return register(caller, body)

    @router.post("/worker/heartbeat")
    def worker_beat(body: Beat, authorization: str = Header()):
        return renew(store, authorization, body)

    @router.post("/worker/claim")
    def worker_claim(body: Claim, authorization: str = Header()):
        with view(store, authorization) as caller:
            if idle(caller, body):
                return None
        with entry(store, authorization) as caller:
            return once(
                caller,
                body.key,
                "claim",
                body.model_dump(mode="json"),
                lambda: claim(caller, body, policy),
            )

    @router.post("/worker/runs/{rid}/progress")
    def worker_progress(
        rid: UUID, body: Progress, x_lease: LeaseHeader, authorization: str = Header()
    ):
        if not body.session and not body.note.strip():
            confirm(rid, x_lease, authorization)
            return {"recorded": True}
        with entry(store, authorization) as caller:
            return progress(caller, rid, x_lease, body)

    @router.post("/worker/runs/{rid}/finish")
    def worker_finish(
        rid: UUID, body: Finish, x_lease: LeaseHeader, authorization: str = Header()
    ):
        try:
            with entry(store, authorization) as caller:
                return once(
                    caller,
                    body.key,
                    "finish",
                    [str(rid), str(x_lease), body.model_dump(mode="json")],
                    lambda: finish(caller, rid, x_lease, body, policy),
                )
        except ValueError as error:
            raise HTTPException(422, "The report cannot be stored.") from error
        except HTTPException as error:
            if error.status_code == 409:
                refused_report(store, authorization, rid, x_lease)
            raise

    @router.post("/worker/runs/{rid}/stop")
    def worker_stop(
        rid: UUID, body: Stopped, x_lease: LeaseHeader, authorization: str = Header()
    ):
        def perform():
            run = held(caller, rid, x_lease)
            release(caller.db, caller.room, run, body.reason, body.retry)
            return {"state": run["state"]}

        with entry(store, authorization) as caller:
            return once(
                caller,
                body.key,
                "stop",
                [str(rid), str(x_lease), body.model_dump(mode="json")],
                perform,
            )

    @router.post("/worker/runs/{rid}/usage")
    def worker_usage(
        rid: UUID, body: Spent, x_lease: LeaseHeader, authorization: str = Header()
    ):
        """What an attempt used, whatever became of it. The lease names the attempt, and
        may have ended. Only the first report counts."""
        with entry(store, authorization) as caller:
            return {
                "recorded": ledger.settle(
                    caller.db,
                    caller.room,
                    caller.agent,
                    x_lease,
                    body.usage.model_dump(),
                )
            }

    @router.get("/worker/pulls")
    def worker_pulls(authorization: str = Header()):
        with view(store, authorization) as caller:
            return repositories.waiting(caller.db, caller.room, caller.agent)

    @router.post("/worker/pulls/{rid}")
    def worker_pulled(rid: UUID, body: Pulled, authorization: str = Header()):
        with entry(store, authorization) as caller:
            if not repositories.report(
                caller.db, caller.room, caller.agent, rid, body.url, body.error
            ):
                raise HTTPException(409, "No accepted change waits for this.")
            return {"recorded": True}

    @router.put("/worker/runs/{rid}/changes")
    def worker_commits(
        rid: UUID,
        body: repositories.Changes,
        x_lease: LeaseHeader,
        authorization: str = Header(),
    ):
        with entry(store, authorization) as caller:
            result = save_changes(caller, rid, x_lease, body, policy)
        return active(result)

    @router.put("/worker/runs/{rid}/artifacts")
    async def worker_artifact(
        rid: UUID,
        request: Request,
        x_lease: LeaseHeader,
        authorization: str = Header(),
        x_filename: str = Header(max_length=1800),
    ):
        def save():
            with entry(store, authorization) as caller:
                return save_artifact(caller, rid, x_lease, filename, data, policy)

        filename = resources.simple_name(unquote(x_filename))
        await run_in_threadpool(confirm, rid, x_lease, authorization)
        data = await body_of(request, resources.LIMIT)
        return active(await run_in_threadpool(save))

    @router.get("/worker/runs/{rid}/workspace")
    def worker_workspace(
        rid: UUID, x_lease: LeaseHeader, authorization: str = Header()
    ):
        with view(store, authorization) as caller:
            files, revision = read_workspace(caller, rid, x_lease)
        return Response(
            pack(files),
            media_type="application/zip",
            headers={"X-Revision": str(revision)},
        )

    @router.get("/worker/runs/{rid}/inputs")
    def worker_inputs(rid: UUID, x_lease: LeaseHeader, authorization: str = Header()):
        with view(store, authorization) as caller:
            files = read_inputs(caller, rid, x_lease)
        return Response(pack(files), media_type="application/zip")

    @router.put("/worker/runs/{rid}/workspace")
    async def worker_changes(
        rid: UUID,
        request: Request,
        x_lease: LeaseHeader,
        authorization: str = Header(),
        x_base: int = Header(ge=0),
    ):
        def save():
            files = workspaces.unpack(data)
            tree = {
                path: hashlib.sha256(content).hexdigest()
                for path, content in files.items()
            }
            with entry(store, authorization) as caller:
                return write_workspace(
                    caller, rid, x_lease, x_base, files, tree, policy
                )

        await run_in_threadpool(confirm, rid, x_lease, authorization)
        data = await body_of(request, workspaces.MAX_TREE)
        return active(await run_in_threadpool(save))

    def active(result):
        # The transaction that ended the run has been saved before this refusal.
        if result is None:
            raise HTTPException(409, "Run authorization changed.")
        return result

    return router
