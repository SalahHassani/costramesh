"""One contract for what an agent can do, on every runtime.

Five questions are answered separately, because a yes to one says nothing about another:
declared (someone says so), runtime (the program can do it at all), granted (this sandbox
allows it), available (it could happen now) and verified (it was seen to work)."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import hooks
from core.work_records import event, people_only

SCHEMA = """
create table capability_proofs(
 room bigint not null, id uuid not null, agent uuid not null, capability text not null,
 works boolean not null, note text not null, subject text not null, run uuid,
 actor text not null, created timestamptz not null default clock_timestamp(),
 primary key(room,id), foreign key(room,agent) references agents(room,id) on delete cascade,
 foreign key(room,run) references agent_runs(room,id) on delete cascade);
create index capability_proof_agent on capability_proofs(room,agent,capability,created desc);
"""
VERSION = 1
PROOF_DAYS = 90
# What the worker protocol itself carries, so no worker has to announce it.
CARRIED = frozenset({"files.read", "files.return", "code.edit"})


@dataclass(frozen=True)
class Contract:
    title: str
    promises: str
    limits: str
    # Any one of these built-in tools gives it to an agent that CostraMesh runs itself.
    tools: tuple[str, ...] = ()
    external: bool = True


RIGHTS = {
    "task.execute": Contract(
        "Work on tasks",
        "Takes tasks assigned to it and submits a result.",
        "A submitted result is not an accepted one.",
    ),
    "task.plan": Contract(
        "Propose mission plans",
        "Suggests tasks for the objective.",
        "A person decides unless the mission is automatic.",
        external=False,
    ),
    "task.delegate": Contract(
        "Delegate subtasks",
        "Proposes subtasks for other agents.",
        "Two levels deep, within the limits of the mission.",
    ),
    "task.review": Contract(
        "Review other agents",
        "Gives a verdict on another agent's result.",
        "A verdict does not accept the work.",
    ),
    "agent.message": Contract(
        "Write to agents",
        "Sends messages inside this sandbox.",
        "Nothing leaves the sandbox.",
    ),
    "memory.recall": Contract(
        "Use its memory",
        "Gets its own memories and the shared ones that fit the task.",
        "Within its memory budget, each with its state and source.",
    ),
    "memory.keep": Contract(
        "Keep memories",
        "Adds to its own and the shared memory, and gets a note on how each run ended.",
        "It cannot verify, edit or delete. Rules and decisions wait for a person.",
    ),
    "memory.verify": Contract(
        "Check shared memory",
        "Verifies or rejects records of other agents, with evidence.",
        "Only kinds that a person opened for it, and never its own records.",
    ),
    "knowledge.read": Contract(
        "Read shared knowledge",
        "Gets matching findings with their sources.",
        "Only within its size limit for one step.",
    ),
    "knowledge.publish": Contract(
        "Publish findings",
        "Adds findings when the run allows it.",
        "Findings are unreviewed until someone assesses them.",
    ),
}
ABILITIES = {
    "files.read": Contract(
        "Read shared files",
        "Reads files of this sandbox that it was given.",
        "Not the files of anyone's computer.",
        ("file.read", "file.search", "file.compare"),
    ),
    "files.return": Contract(
        "Return files",
        "Adds new versions of files to this sandbox.",
        "Up to 5 MiB for each file.",
        ("file.write",),
    ),
    "code.edit": Contract(
        "Change code",
        "Changes files in its own copy of a project.",
        "The project changes only after a person approves.",
        ("code.write", "code.replace"),
    ),
    "commands.run": Contract(
        "Run commands",
        "Starts programs such as tests while it works.",
        "Says nothing about network access, administrator rights or your browser.",
        ("code.check",),
    ),
    "run.isolated": Contract(
        "Work in a container",
        "Its tool sees only its own run, and reaches only the listed hosts.",
        "The container engine and the host's kernel are still trusted.",
    ),
    "web.read": Contract(
        "Read web pages",
        "Reads public pages of hosts that the operator listed.",
        "No sign-in, no forms, no downloads and no browser.",
        ("web.fetch",),
    ),
    "session.resume": Contract(
        "Continue its own conversation",
        "Goes on where it stopped after an interruption, on the same worker.",
        "Another worker starts from the task and the returned files.",
    ),
    "usage.cost": Contract(
        "Report its cost",
        "Reports an amount for each run.",
        "It is the tool's own figure, not an invoice.",
    ),
}
CATALOG = {**RIGHTS, **ABILITIES}
OPEN = re.compile(r"(skill|tool):[^\x00]*\S[^\x00]*")
Name = Annotated[str, Field(min_length=1, max_length=140)]


class Need(BaseModel):
    """What a task needs from its agent. Verified asks for proof, not for a claim."""

    model_config = ConfigDict(extra="forbid")
    capability: Name
    verified: bool = False


class Proof(BaseModel):
    model_config = ConfigDict(extra="forbid")
    works: bool
    note: str = Field(max_length=1000, pattern=r"\S")
    run: UUID | None = None


def known(name):
    return name in CATALOG or bool(OPEN.fullmatch(name))


def check_known(needs):
    for need in needs:
        if not known(need["capability"]):
            raise HTTPException(
                422,
                f"Unknown capability {need['capability']}. Use one from the list, "
                "or skill: or tool: with a name.",
            )


def describe():
    return {
        "version": VERSION,
        "levels": {
            "declared": "Its owner or its worker says so.",
            "runtime": "The program that runs it can do this. Null if it did not say.",
            "granted": "This sandbox allows it.",
            "available": "It could be used right now.",
            "verified": "A person or accepted work showed that it works, with this "
            f"program and model, in the last {PROOF_DAYS} days.",
        },
        "capabilities": [
            {
                "id": name,
                "kind": "right" if name in RIGHTS else "ability",
                "title": item.title,
                "promises": item.promises,
                "limits": item.limits,
                "native": bool(item.tools) or name in RIGHTS,
                "external": item.external and name != "web.read",
            }
            for name, item in CATALOG.items()
        ],
        "open": {
            "skill:NAME": "A skill from the agent's profile, such as skill:python.",
            "tool:ID": "A connected tool, such as tool:file.read.",
        },
    }


def subject(route):
    """What was shown to work. Another program version or model needs its own proof."""
    if route.get("runtime"):
        return f"{route['runtime']} {route.get('version', '')}".strip()
    return f"{route.get('provider', '')}/{route.get('model', '')}"


def profile(db, room, agent):
    row = db.execute(
        """select a.config,a.paused,a.shared,c.agent is not null,a.owner from agents a
        left join agent_credentials c on c.room=a.room and c.agent=a.id
        where a.room=%s and a.id=%s""",
        (room, agent),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent unavailable.")
    return dict(zip(("config", "paused", "shared", "key", "owner"), row))


def workers(db, room, agent, instance=None):
    return [
        {
            "runtime": row[0],
            "version": row[1],
            # A worker from before this contract announced nothing.
            "features": {*row[2], *CARRIED} if row[2] else set(CARRIED),
            "told": bool(row[2]),
            "online": row[3],
        }
        for row in db.execute(
            """select w.runtime,w.version,w.details->'capabilities',
              coalesce(w.heartbeat>clock_timestamp()-interval '45 seconds',false)
            from gateway_workers w join gateway_credentials c on c.room=w.room and c.id=w.credential
            where w.room=%s and w.agent=%s and c.revoked is null and c.expires>clock_timestamp()
              and (%s::uuid is null or w.instance=%s) order by w.heartbeat desc nulls last""",
            (room, agent, instance, instance),
        )
    ]


def proofs(db, room, agent):
    """The newest word on each capability, from a person or from accepted work."""
    found = {}
    for name, works, note, about, run, actor, created in db.execute(
        """select distinct on (capability) capability,works,note,subject,run,actor,created
        from capability_proofs where room=%s and agent=%s
        order by capability,created desc,id""",
        (room, agent),
    ):
        found[name] = {
            "works": works,
            "note": note,
            "subject": about,
            "run": run,
            "by": actor,
            "how": "person",
            "at": created,
        }
    for run, reviewer, body, route, ended in db.execute(
        """select r.id,r.checkpoint->>'reviewer',t.body,s.route,s.started from agent_runs r
        join work_tasks t on t.room=r.room and t.key=r.task
        join lateral (select route,started from agent_run_steps where room=r.room and run=r.id
          and state='completed' order by step desc limit 1) s on true
        where r.room=%s and r.agent=%s and r.state='completed'
          and r.checkpoint->>'reviewer' is not null order by s.started desc limit 200""",
        (room, agent),
    ):
        skills = [*body.get("capabilities", []), *body.get("technologies", [])]
        for name in {
            *("skill:" + tag.casefold() for tag in skills),
            *(need["capability"] for need in body.get("requires", [])),
        }:
            if name not in found or found[name]["at"] < ended:
                found[name] = {
                    "works": True,
                    "note": "",
                    "subject": subject(route),
                    "run": run,
                    "by": reviewer,
                    "how": "accepted work",
                    "at": ended,
                }
    return found


def verdict(proof, subjects):
    if not proof:
        return {"state": "unverified"}
    detail = {key: proof[key] for key in ("by", "how", "at", "run", "note")}
    if proof["subject"] not in subjects:
        return {**detail, "state": "expired", "reason": "The program or model changed."}
    if datetime.now(UTC) - proof["at"] > timedelta(days=PROOF_DAYS):
        return {**detail, "state": "expired", "reason": "The proof is too old."}
    return {**detail, "state": "verified" if proof["works"] else "failed"}


class Contracts:
    """All levels for one agent, or for one of its workers."""

    def __init__(self, db, room, agent, instance=None):
        self.agent = profile(db, room, agent)
        self.config = config = self.agent["config"]
        self.outside = config["provider"] == "external"
        self.workers = workers(db, room, agent, instance) if self.outside else []
        self.tools = (
            set() if self.outside else set(hooks.call("granted_tools", db, room, agent))
        )
        self.proofs = proofs(db, room, agent)
        self.skills = {tag.casefold() for tag in config["capabilities"]}
        if self.outside:
            self.subjects = {subject(worker) for worker in self.workers}
            self.awake = any(worker["online"] for worker in self.workers)
        else:
            models = [config["model"], *config.get("alternative_models", [])]
            self.subjects = {f"{config['provider']}/{model}" for model in models}
            if config["provider"] == "deterministic":
                self.subjects = {"deterministic/deterministic"}
            self.awake = self.agent["key"] or config["provider"] in (
                "deterministic",
                "ollama",
            )

    def names(self):
        return [
            *CATALOG,
            *sorted("tool:" + tool for tool in self.tools),
            *sorted("skill:" + tag for tag in self.skills),
        ]

    def runtime(self, name):
        """Whether the program can do it. None if its worker did not say."""
        if name.startswith("skill:"):
            return None  # No program can tell. Only proof can.
        if name.startswith("tool:"):
            return not self.outside
        item = CATALOG[name]
        if name in RIGHTS:
            return item.external or not self.outside
        if not self.outside:
            return bool(item.tools)
        if name in CARRIED or any(
            name in worker["features"] for worker in self.workers
        ):
            return True
        told = any(worker["told"] for worker in self.workers)
        return False if told or name == "web.read" else None

    def entry(self, name):
        kind = name.split(":")[0] if ":" in name else None
        runtime = self.runtime(name)
        if kind == "skill":
            declared = granted = name.removeprefix("skill:").casefold() in self.skills
        elif kind == "tool":
            declared = granted = name.removeprefix("tool:") in self.tools
        elif name in RIGHTS:
            declared = granted = name in self.config["permissions"]
        elif self.outside:
            # The run decides about commands and isolation, so the profile has no say.
            declared, granted = (
                bool(runtime),
                "task.execute" in self.config["permissions"],
            )
        else:
            declared = granted = bool(self.tools & set(CATALOG[name].tools))
        ready = declared and granted and runtime is not False
        available = bool(
            ready
            and self.agent["shared"]
            and not self.agent["paused"]
            and (
                self.awake
                if name in RIGHTS or kind or not self.outside
                else any(w["online"] and name in w["features"] for w in self.workers)
            )
        )
        proof = verdict(self.proofs.get(name.casefold()), self.subjects)
        item = CATALOG.get(name)
        return {
            "id": name,
            "kind": kind or ("right" if name in RIGHTS else "ability"),
            "title": item.title if item else name.split(":", 1)[1],
            "promises": item.promises if item else "",
            "limits": item.limits if item else "",
            "declared": declared,
            "runtime": runtime,
            "granted": granted,
            "available": available and proof["state"] != "failed",
            "verified": proof,
        }

    def unmet(self, needs):
        """Why the agent cannot take a task, in words. Being offline is not a reason."""
        reasons = []
        for need in needs:
            entry = self.entry(need["capability"])
            title = entry["title"]
            if entry["verified"]["state"] == "failed":
                reasons.append(f"{title}: a person noted that it does not work.")
            elif entry["runtime"] is None and entry["kind"] == "ability":
                reasons.append(f"{title}: no connected worker says that it can.")
            elif entry["runtime"] is False:
                reasons.append(f"{title}: its program cannot do this.")
            elif not entry["granted"] or not entry["declared"]:
                reasons.append(f"{title}: not declared or not allowed.")
            elif need.get("verified") and entry["verified"]["state"] != "verified":
                reasons.append(f"{title}: not verified.")
        return reasons


def unmet(db, room, agent, needs, instance=None):
    return Contracts(db, room, agent, instance).unmet(needs) if needs else []


def chosen(needs, settings, outside):
    """What the settings of one run leave out although the task needs it."""
    for need in needs:
        name = need["capability"]
        if outside:
            policy = settings["external"]
            allowed = {
                "commands.run": policy["commands"] or policy["isolated"],
                "run.isolated": policy["isolated"],
                "code.edit": policy["access"] == "write",
                "files.return": policy["access"] == "write",
            }.get(name, True)
        else:
            tools = set(settings["connected_tools"])
            wanted = (
                {name.removeprefix("tool:")}
                if name.startswith("tool:")
                else set(CATALOG[name].tools if name in CATALOG else ())
            )
            allowed = not wanted or bool(wanted & tools)
        if not allowed:
            title = CATALOG[name].title if name in CATALOG else name
            raise HTTPException(
                409, f"The task needs this, but the run does not allow it: {title}."
            )


def routes(access):
    from security.access_control import protected

    router = APIRouter()

    @router.get("/capabilities")
    def catalog(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return describe()

    @router.get("/agents/{agent}/capabilities")
    def contract(agent: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            found = Contracts(db, room, agent)
            if not found.agent["shared"] and found.agent["owner"] != actor:
                raise HTTPException(404, "Agent unavailable.")
            return {
                "version": VERSION,
                "agent": agent,
                "capabilities": [found.entry(name) for name in found.names()],
            }

    @router.post("/agents/{agent}/capabilities/{name}/proofs", status_code=201)
    def prove(agent: UUID, name: str, body: Proof, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            if len(name) > 140 or not known(name):
                raise HTTPException(422, "Unknown capability.")
            found = Contracts(db, room, agent)
            if not found.agent["shared"]:
                raise HTTPException(404, "Agent unavailable.")
            if not found.subjects:
                raise HTTPException(409, "Connect a worker first. A proof names it.")
            about = subject(found.workers[0]) if found.outside else min(found.subjects)
            if body.run:
                row = db.execute(
                    """select s.route from agent_runs r join agent_run_steps s
                      on s.room=r.room and s.run=r.id
                    where r.room=%s and r.id=%s and r.agent=%s order by s.step desc limit 1""",
                    (room, body.run, agent),
                ).fetchone()
                if not row:
                    raise HTTPException(422, "Name a run of this agent as evidence.")
                about = subject(row[0])
            db.execute(
                """insert into capability_proofs(room,id,agent,capability,works,note,subject,run,actor)
                values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    room,
                    uuid4(),
                    agent,
                    name.casefold(),
                    body.works,
                    body.note,
                    about,
                    body.run,
                    actor,
                ),
            )
            event(
                db,
                room,
                None,
                actor,
                "agent.capability." + ("verified" if body.works else "failed"),
                agent=str(agent),
                capability=name,
            )
            return Contracts(db, room, agent).entry(name)

    return router
