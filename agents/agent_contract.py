"""One description of every agent, whatever runs it.

It is calculated when somebody asks, from the profile, the worker's registration, the
stored proof and the runs. What an agent says, what was seen, what the owner allows and
what works right now stay in separate lists, because none of them follows from another."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException

from agents import capabilities, worker_status
from core.work_records import people_only
from security.access_control import protected

SCHEMA_NAME = "costramesh.agent-contract"
VERSION = 1
WAITING = ("waiting_for_human", "waiting_for_tool", "verifying", "paused")
FAULTS = ("failed", "interrupted", "indeterminate")
RECENT = 10

STATES = {
    "revoked": "Its worker keys were withdrawn or have expired.",
    "blocked": "Something that a person must change keeps it from working.",
    "disconnected": "Nothing that runs it is connected.",
    "busy": "It works on as many tasks as it can take.",
    "online": "It is connected but may not take tasks.",
    "available": "It can take a task now.",
}
# How a run ends early. No protocol can take back what an agent has already done.
CANCELLATION = {
    "native": ("before the next step", "A model answer that is on its way is dropped."),
    "local": ("the program is ended", "Everything that the program started ends too."),
    "acp": (
        "asked, then ended",
        "The agent is told first and has a few seconds. Then its processes end.",
    ),
    "a2a": ("asked", "The other system decides whether it stops."),
    "mcp": ("at the next contact", "The app learns of it when it uses a tool again."),
    "other": ("at the next heartbeat", "The worker is told to stop. It has to obey."),
}
FORMATS = {
    "native": (["text/plain", "sandbox files"], ["text/plain", "sandbox files"]),
    "a2a": (["text/plain"], ["text/plain", "files up to 5 MiB"]),
}
FILES = (
    ["text/plain", "any file, as a folder"],
    ["text/plain", "any file up to 5 MiB", "a code revision"],
)


def presence(found, workload, model_workers):
    """Exactly one state, and why. The order decides when several are true."""
    agent = found.agent
    if found.outside and found.issued and not agent["key"]:
        return "revoked", STATES["revoked"]
    if agent["paused"]:
        return "blocked", "Its owner paused it."
    if not agent["shared"]:
        return "blocked", "Its owner has not shared it with this sandbox."
    if not found.outside and not found.awake:
        return "blocked", "It has no provider key."
    if found.outside and not found.issued:
        return "disconnected", "No worker key was ever made for it."
    if found.outside and not found.awake:
        return "disconnected", "No worker of it was seen in the last 45 seconds."
    if not found.outside and not model_workers["ready"]:
        return "disconnected", "No worker process of this installation is running."
    if "task.execute" not in found.config["permissions"]:
        return "online", STATES["online"]
    if workload["running"] >= workload["slots"]:
        return "busy", STATES["busy"]
    return "available", STATES["available"]


def kind_of(found, runtime):
    if not found.outside:
        return "native"
    if runtime in ("claude-code", "codex"):
        return "local"
    return runtime if runtime in ("a2a", "acp", "mcp") else "other"


class Reader(capabilities.Contracts):
    """The capability levels, plus what a contract needs of keys and workers."""

    def __init__(self, db, room, agent):
        super().__init__(db, room, agent)
        self.issued = self.expires = None
        if self.outside:
            self.issued, live, self.expires = db.execute(
                """select count(*)>0,
                  coalesce(bool_or(revoked is null and expires>clock_timestamp()),false),
                  max(expires) filter(where revoked is null and expires>clock_timestamp())
                from gateway_credentials where room=%s and agent=%s""",
                (room, agent),
            ).fetchone()
            self.agent["key"] = live


def connections(db, room, agent):
    return [
        {
            "instance": row[0],
            "runtime": row[1],
            "version": row[2] or None,
            "environment": row[3] or {},
            "slots": row[4],
            "seen": row[5],
            "since": row[6],
            "reconnections": row[7] - 1,
            "online": row[8],
        }
        for row in db.execute(
            """select w.instance,w.runtime,w.version,w.details->'environment',w.slots,
              w.heartbeat,w.connected,w.connections,
              coalesce(w.heartbeat>clock_timestamp()-interval '45 seconds',false)
            from gateway_workers w join gateway_credentials c on c.room=w.room and c.id=w.credential
            where w.room=%s and w.agent=%s and c.revoked is null and c.expires>clock_timestamp()
            order by w.heartbeat desc nulls last limit 20""",
            (room, agent),
        )
    ]


def workload_of(db, room, agent, slots):
    running, queued, waiting = db.execute(
        """select count(*) filter(where state='running'),count(*) filter(where state='ready'),
          count(*) filter(where state=any(%s)) from agent_runs where room=%s and agent=%s""",
        (list(WAITING), room, agent),
    ).fetchone()
    return {"running": running, "queued": queued, "waiting": waiting, "slots": slots}


def health_of(db, room, agent, seen, expires):
    """From the last attempts. One lost attempt is ordinary, several in a row are not."""
    states = [
        state
        for (state,) in db.execute(
            """select s.state from agent_run_steps s join agent_runs r
              on r.room=s.room and r.id=s.run
            where s.room=%s and r.agent=%s and s.state<>'running'
            order by s.started desc limit %s""",
            (room, agent, RECENT),
        )
    ]
    streak = 0
    for state in states:
        if state not in FAULTS:
            break
        streak += 1
    faults = sum(state in FAULTS for state in states)
    if not states:
        state = "unknown"
    elif streak >= 3:
        state = "failing"
    else:
        state = "degraded" if faults * 3 >= len(states) and faults else "healthy"
    left = (expires - datetime.now(UTC)).total_seconds() if expires else None
    return {
        "state": state,
        "attempts_looked_at": len(states),
        "faults": faults,
        "faults_in_a_row": streak,
        "last_seen": seen,
        "key_expires": expires,
        "key_expires_soon": left is not None and left < 3 * 86400,
    }


def words(value):
    return [item for item in (part.strip() for part in value.split(",")) if item]


def contract(db, room, agent, found=None):
    found = found or Reader(db, room, agent)
    config = found.config
    alive = connections(db, room, agent) if found.outside else []
    online = [item for item in alive if item["online"]]
    newest = (online or alive or [None])[0]
    if found.outside:
        runtime = newest["runtime"] if newest else config.get("tool") or "external"
        version = newest["version"] if newest else None
        protocol = {"name": "worker protocol", "version": 1}
        slots = sum(item["slots"] for item in online)
    else:
        runtime, version = "native", None
        protocol = {"name": "built in", "version": None}
        slots = 1
    said = newest["environment"] if newest else {}
    kind = kind_of(found, runtime)
    workload = workload_of(db, room, agent, slots)
    models = worker_status.capacity(db)
    state, reason = presence(found, workload, models)
    entries = [found.entry(name) for name in found.names()]
    able = {item["id"]: item for item in entries}
    inputs, outputs = FORMATS.get(kind, FILES)
    cancel, limits = CANCELLATION[kind]
    costs = found.outside and able["usage.cost"]["runtime"]
    isolated = able["run.isolated"]["runtime"]
    name = db.execute(
        "select name from agents where room=%s and id=%s", (room, agent)
    ).fetchone()[0]
    return {
        "schema": SCHEMA_NAME,
        "version": VERSION,
        "identity": {
            "agent": agent,
            "name": name,
            "owner": found.agent["owner"],
            "note": "Stays the same when the program, the model or the key changes.",
        },
        "runtime": {
            "id": runtime,
            "version": version,
            "provider": config["provider"],
            "model": said.get("model") or config["model"] or None,
            "protocol": protocol,
            "connections": alive,
        },
        "capabilities": {
            "declared": [item["id"] for item in entries if item["declared"]],
            "verified": [
                item["id"]
                for item in entries
                if item["verified"]["state"] == "verified"
            ],
            "granted": [item["id"] for item in entries if item["granted"]],
            "available": [item["id"] for item in entries if item["available"]]
            if state in ("available", "busy")
            else [],
            # A name that only the other side gave itself. It counts for nothing here.
            "said_by_itself": words(said.get("skills", "")),
        },
        "permissions": {
            "rights": sorted(config["permissions"]),
            "tools": sorted(found.tools),
        },
        "availability": {"state": state, "reason": reason},
        "health": health_of(
            db,
            room,
            agent,
            max((item["seen"] for item in alive if item["seen"]), default=None),
            found.expires,
        ),
        "workload": workload,
        "formats": {
            "inputs": words(said.get("inputs", "")) or inputs,
            "outputs": words(said.get("outputs", "")) or outputs,
        },
        "cancellation": {"supported": True, "how": cancel, "limits": limits},
        "usage_reporting": {
            "tokens": not found.outside or kind == "local",
            "cost": "estimated" if not found.outside else "reported" if costs else None,
            "note": ""
            if not found.outside or kind == "local"
            else "What it uses is unknown, unless its worker reports it.",
        },
        "isolation": {
            "supported": bool(isolated) if found.outside else None,
            "now": said.get("isolation", "unknown")
            if found.outside
            else "runs no programs of its own",
            "commands": said.get("commands") if found.outside else None,
        },
    }


def routes(access):
    router = APIRouter()

    @router.get("/agent-contracts")
    def everyone(authorization: str = Header()):
        """The agents of this sandbox in one form, so that programs can compare them."""
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            return [
                contract(db, room, aid)
                for (aid,) in db.execute(
                    """select id from agents where room=%s and (shared or owner=%s)
                    order by name,id limit 100""",
                    (room, actor),
                ).fetchall()
            ]

    @router.get("/agents/{agent}/contract")
    def one(agent: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            found = Reader(db, room, agent)
            if not found.agent["shared"] and found.agent["owner"] != actor:
                raise HTTPException(404, "Agent unavailable.")
            return contract(db, room, agent, found)

    return router
