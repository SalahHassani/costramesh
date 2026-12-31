"""What one agent keeps for itself between tasks, with its source, certainty and an end.
What all agents of a sandbox share is in shared_memory.py.

An agent can say what it observed, inferred or assumed. Only a person verifies. Nothing
that changes how agents behave, or that all of them read, is used before a person agrees."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agents.agent_actions import Contribution, NewMemory
from core import hooks
from core.work_records import event, member_is_human
from knowledge import shared_memory
from missions import planning
from security.access_control import protected

SCHEMA = """
create table agent_memories(
 room bigint not null references rooms on delete cascade, id uuid not null, agent uuid,
 category text not null check(category in
   ('working','episodic','semantic','procedural','preference','team')),
 task text, content text not null, state text not null check(state in
   ('observed','inferred','assumed','verified','rejected','superseded')),
 confidence text not null check(confidence in ('low','medium','high')),
 approved boolean, source jsonb not null, author text not null, version int not null default 1,
 conflicts uuid, verifier text, verified timestamptz, expires timestamptz, review timestamptz,
 used int not null default 0, last_used timestamptz,
 created timestamptz not null default clock_timestamp(),
 updated timestamptz not null default clock_timestamp(), primary key(room,id),
 check((category='team')=(agent is null)),
 foreign key(room,agent) references agents(room,id) on delete cascade,
 foreign key(room,conflicts) references agent_memories(room,id) on delete set null(conflicts)
   deferrable initially deferred);
create index agent_memory_owner on agent_memories(room,agent,category);
create index agent_memory_conflict on agent_memories(room,conflicts) where conflicts is not null;
create table agent_memory_versions(
 room bigint not null, memory uuid not null, version int not null, content text not null,
 state text not null, confidence text not null, approved boolean, author text not null,
 note text not null, created timestamptz not null default clock_timestamp(),
 primary key(room,memory,version),
 foreign key(room,memory) references agent_memories(room,id) on delete cascade);
"""
Category = Literal[
    "working", "episodic", "semantic", "procedural", "preference", "team"
]
Certainty = Literal["low", "medium", "high"]
# These steer later work or reach every agent. A page that misled one agent once must
# not do so forever.
NEEDS_APPROVAL = frozenset({"procedural", "preference", "team"})
LIVE = ("observed", "inferred", "assumed", "verified")
DAYS = {"working": 14, "episodic": 180}
LIMIT = 500
BUDGET = 4000
MOST = 24
COLUMNS = (
    "id,agent,category,task,content,state,confidence,approved,source,author,version,"
    "conflicts,verifier,verified,expires,review,used,last_used,created,updated"
)
Text = Annotated[str, Field(max_length=2000, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
Note = Annotated[str, Field(max_length=1000, pattern=r"^[^\x00]*$")]


class Written(BaseModel):
    """A memory that a person writes."""

    model_config = ConfigDict(extra="forbid")
    agent: UUID | None = None
    category: Category
    content: Text
    state: Literal["verified", "observed", "inferred", "assumed"] = "verified"
    confidence: Certainty = "high"
    task: planning.TaskKey | None = None
    expires: AwareDatetime | None = None
    review: AwareDatetime | None = None


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    content: Text | None = None
    state: Literal["verified", "observed", "inferred", "assumed"] | None = None
    confidence: Certainty | None = None
    expires: AwareDatetime | None = None
    review: AwareDatetime | None = None
    note: Note = ""


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    decision: Literal["approve", "verify", "reject"]
    note: Note = ""


def normal(text):
    return " ".join(text.casefold().split())


def rows(db, query, values):
    cursor = db.execute(query, values)
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def load(db, room, mid):
    found = rows(
        db,
        f"select {COLUMNS} from agent_memories where room=%s and id=%s",
        (room, mid),
    )
    if not found:
        raise HTTPException(404, "Memory unavailable.")
    return found[0]


def keep_version(db, room, mid, author, note=""):
    db.execute(
        """insert into agent_memory_versions(room,memory,version,content,state,confidence,
          approved,author,note) select room,id,version,content,state,confidence,approved,%s,%s
        from agent_memories where room=%s and id=%s""",
        (author, note, room, mid),
    )


def change(db, room, mid, author, note="", **values):
    """Every change adds a version, so an assumption cannot turn into a fact unseen."""
    names = ",".join(f"{name}=%s" for name in values)
    db.execute(
        f"""update agent_memories set {names},version=version+1,updated=clock_timestamp()
        where room=%s and id=%s""",
        (*values.values(), room, mid),
    )
    keep_version(db, room, mid, author, note)


def record(db, room, author, *, agent, category, content, source, **values):
    """Add one memory. Return its id, or raise ValueError with a reason."""
    owner = None if category == "team" else agent
    same = [
        item
        for item in rows(
            db,
            f"""select {COLUMNS} from agent_memories where room=%s and category=%s
            and agent is not distinct from %s and lower(regexp_replace(content,'\\s+',' ','g'))
              =lower(regexp_replace(%s,'\\s+',' ','g'))""",
            (room, category, owner, content.strip()),
        )
        if item["task"] == values.get("task") or category != "working"
    ]
    for item in same:
        if item["state"] == "rejected":
            raise ValueError("A person rejected this memory before.")
        if item["state"] in LIVE and not over(item):
            return item["id"]
    count = db.execute(
        """select count(*) from agent_memories where room=%s and agent is not distinct from %s
        and state<>all(%s)""",
        (room, owner, ["rejected", "superseded"]),
    ).fetchone()[0]
    if count >= LIMIT:
        raise ValueError("This memory is full. A person must remove entries first.")
    mid = uuid4()
    fields = {
        "room": room,
        "id": mid,
        "agent": owner,
        "category": category,
        "content": content.strip(),
        "source": Jsonb(source),
        "author": author,
        **values,
    }
    db.execute(
        f"""insert into agent_memories({",".join(fields)},expires)
        values({",".join(["%s"] * len(fields))},
          coalesce(%s,clock_timestamp()+%s*interval '1 day'))""",
        (*fields.values(), None, DAYS.get(category)),
    )
    keep_version(db, room, mid, author)
    return mid


def over(item):
    return bool(item["expires"] and item["expires"] <= datetime.now(UTC))


def remember(db, room, run, config, items):
    """Keep what the agent reported. A refusal is noted and changes nothing else."""
    from agents import agent_runs

    if not items:
        return
    author = f"agent:{run['agent']}"
    kept, refused = [], []
    for item in items:
        try:
            if "memory.keep" not in config["permissions"]:
                raise ValueError("The agent may not keep memories.")
            with db.transaction():
                if item.category == "team":
                    share(db, room, run, author, item)
                else:
                    kept.append(str(propose(db, room, run, author, item)))
        except (ValueError, HTTPException) as error:
            refused.append(str(getattr(error, "detail", error))[:200])
    if kept:
        event(
            db,
            room,
            run["task"],
            author,
            "agent.memory.kept",
            run=str(run["id"]),
            memories=kept,
        )
    if refused:
        agent_runs.note(
            db, room, run, {"kind": "memory_refused", "reason": " ".join(refused)[:400]}
        )


def share(db, room, run, author, item):
    """Workers from before the shared memory call it the memory of the team."""
    shared_memory.add(
        db,
        room,
        ("agent", author),
        Contribution(
            category="fact",
            title=" ".join(item.content.split())[:120],
            content=item.content,
            basis=item.basis,
            confidence=item.confidence,
        ),
        source={"kind": "run", "run": str(run["id"]), "task": run["task"]},
        task=run["task"],
        run=run["id"],
    )


def propose(db, room, run, author, item):
    source = {"kind": "run", "run": str(run["id"]), "task": run["task"]}
    values = {
        "agent": run["agent"],
        "category": item.category,
        "content": item.content,
        "source": source,
        "state": item.basis,
        "confidence": item.confidence,
        "approved": None if item.category in NEEDS_APPROVAL else True,
        "task": run["task"] if item.category == "working" else None,
    }
    if not item.replaces:
        return record(db, room, author, **values)
    try:
        old = load(db, room, UUID(item.replaces))
    except ValueError as error:
        raise ValueError("That memory to replace is unknown.") from error
    if old["agent"] not in (None, run["agent"]) or old["state"] not in LIVE:
        raise ValueError("Only a current memory of this agent can be replaced.")
    if old["category"] != item.category:
        raise ValueError("A replacement keeps the category.")
    if old["state"] == "verified" or old["agent"] is None or old["verifier"]:
        # The agent disagrees with a person. The person decides, and both are shown.
        return record(
            db, room, author, **{**values, "approved": None, "conflicts": old["id"]}
        )
    new = record(db, room, author, **values)
    if new != old["id"]:
        change(
            db,
            room,
            old["id"],
            author,
            f"Replaced by {new}.",
            state="superseded",
        )
    return new


@hooks.provides("run_ended")
def experience(db, room, run, outcome, changes):
    """The server writes how a run ended. This does not depend on what the agent says."""
    row = db.execute(
        "select config->'permissions' from agents where room=%s and id=%s",
        (room, run["agent"]),
    ).fetchone()
    if not row or "memory.keep" not in row[0]:
        return
    title = db.execute(
        "select body->>'title' from work_tasks where room=%s and key=%s",
        (room, run["task"]),
    ).fetchone()[0]
    asked = [
        note["text"]
        for note in run["checkpoint"].get("journal", [])
        if note.get("kind") == "human_instruction"
    ]
    if outcome == "completed":
        shared_memory.outcome(db, room, run, changes["reviewer"])
        text = f"{title}: accepted by {changes['reviewer']}."
        summary = (run["checkpoint"].get("submission") or {}).get("summary", "")
        text += f" Result: {summary[:600]}" if summary else ""
    else:
        text = f"{title}: failed. {str(changes.get('reason', ''))[:600]}"
    if asked:
        text += " A person had asked: " + " / ".join(asked)[-600:]
    try:
        with db.transaction():
            record(
                db,
                room,
                "system",
                agent=run["agent"],
                category="episodic",
                content=text.replace("\x00", ""),
                source={"kind": "run", "run": str(run["id"]), "task": run["task"]},
                state="observed",
                confidence="high",
                approved=True,
            )
    except ValueError:
        pass  # A full memory must not stop the work.


RANK = {"verified": 3, "observed": 2, "inferred": 1, "assumed": 0}


def recall(db, room, run, task, config):
    """The most useful memories for this task within the agent's budget."""
    if "memory.recall" not in config["permissions"]:
        return []
    text = f"{task['title']} {task['instructions']}"
    terms = list(dict.fromkeys(re.findall(r"[^\W_]{4,30}", text.casefold())))[:12]
    found = rows(
        db,
        """with wanted as (select websearch_to_tsquery('simple',%s) as query)
        select m.id,m.category,m.content,m.state,m.confidence,m.source,m.version,m.created,
          m.verified,m.review,m.task,ts_rank(to_tsvector('simple',m.content),w.query) as rank,
          exists(select 1 from agent_memories c where c.room=m.room and c.conflicts=m.id
            and c.approved is null and c.state=any(%s)) as disputed
        from agent_memories m, wanted w
        where m.room=%s and m.agent=%s and m.approved
          and m.state=any(%s) and (m.expires is null or m.expires>clock_timestamp())
          and case when m.category='working' then m.task=%s
            when m.category in ('procedural','preference') then true
            else to_tsvector('simple',m.content) @@ w.query end
        order by m.updated desc limit 200""",
        (" OR ".join(terms), list(LIVE), room, run["agent"], list(LIVE), run["task"]),
    )
    found.sort(
        key=lambda m: (
            m["category"] != "working",
            m["category"] not in ("preference", "procedural"),
            -m["rank"],
            -RANK[m["state"]],
            -m["created"].timestamp(),
        )
    )
    left = config.get("memory_budget", BUDGET)
    chosen: list[dict[str, str]] = []
    for item in found:
        if len(chosen) >= MOST:
            break
        if len(item["content"]) > left:
            continue
        left -= len(item["content"])
        entry = {
            "id": str(item["id"]),
            "category": item["category"],
            "content": item["content"],
            "state": item["state"],
            "confidence": item["confidence"],
            "from": item["source"].get("task") or item["source"]["kind"],
            "since": item["created"].date().isoformat(),
        }
        if item["disputed"]:
            entry["warning"] = "Something newer contradicts this. Check it."
        elif item["review"] and item["review"] <= datetime.now(UTC):
            entry["warning"] = "This was due for a check and may be outdated."
        chosen.append(entry)
    return chosen


def used(db, room, run, memories):
    """Note which memories a step was given, so that a result can be explained later."""
    if not memories:
        return
    ids = [UUID(item["id"]) for item in memories]
    versions = db.execute(
        """update agent_memories set used=used+1,last_used=clock_timestamp()
        where room=%s and id=any(%s) returning id,version""",
        (room, ids),
    ).fetchall()
    run["checkpoint"] = {
        **run["checkpoint"],
        "memories": [{"id": str(i), "version": v} for i, v in versions],
    }
    db.execute(
        "update agent_runs set checkpoint=%s where room=%s and id=%s",
        (Jsonb(run["checkpoint"]), room, run["id"]),
    )


def settle(db, room, item, actor, body):
    """A person's decision. Choosing one side of a conflict ends the other."""
    if item["state"] not in LIVE:
        raise HTTPException(409, "This memory is no longer in use.")
    if body.decision == "reject":
        change(db, room, item["id"], actor, body.note, state="rejected", approved=False)
        return
    values: dict[str, object] = {"approved": True}
    if body.decision == "verify":
        values.update(state="verified", verifier=actor, verified=datetime.now(UTC))
    rivals = db.execute(
        """select id from agent_memories where room=%s and state=any(%s)
        and (conflicts=%s or id=%s)""",
        (room, list(LIVE), item["id"], item["conflicts"]),
    ).fetchall()
    for (rival,) in rivals:
        change(db, room, rival, actor, f"{item['id']} was chosen.", state="superseded")
    change(db, room, item["id"], actor, body.note, **values, conflicts=None)


def routes(access):
    router = APIRouter(prefix="/agent-memory")

    def allowed(db, room, actor, agent):
        """An agent's memory belongs to its owner."""
        protected(db, room)
        if not member_is_human(db, room, actor):
            raise HTTPException(403, "Only people manage memories.")
        if agent is None:
            raise HTTPException(410, "Team memory is now part of /shared-memory.")
        if not db.execute(
            "select 1 from agents where room=%s and id=%s and owner=%s",
            (room, agent, actor),
        ).fetchone():
            raise HTTPException(404, "Memory unavailable.")

    def opened(db, room, actor, mid, version=None):
        item = load(db, room, mid)
        allowed(db, room, actor, item["agent"])
        if version is not None and item["version"] != version:
            raise HTTPException(409, "The memory changed. Load it again.")
        return item

    def told(db, room, actor, kind, item):
        event(
            db,
            room,
            None,
            actor,
            "agent.memory." + kind,
            memory=str(item["id"]),
            agent=str(item["agent"]) if item["agent"] else None,
        )

    def listing(db, room, agent, category="", state="", q="", limit=200):
        return rows(
            db,
            f"""select {COLUMNS} from agent_memories where room=%s
            and agent is not distinct from %s and (%s='' or category=%s)
            and (%s='' or state=%s) and (%s='' or strpos(lower(content),lower(%s))>0)
            order by (approved is null and state=any(%s)) desc,updated desc,id limit %s""",
            (room, agent, category, category, state, state, q, q, list(LIVE), limit),
        )

    @router.get("")
    def browse(
        authorization: str = Header(),
        agent: UUID | None = None,
        category: str = Query(default="", max_length=20),
        state: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=200, pattern=r"^[^\x00]*$"),
    ):
        with access(authorization, "read") as (db, room, actor):
            allowed(db, room, actor, agent)
            return listing(db, room, agent, category, state, q)

    @router.get("/export")
    def export(authorization: str = Header(), agent: UUID | None = None):
        with access(authorization, "read") as (db, room, actor):
            allowed(db, room, actor, agent)
            found = listing(db, room, agent, limit=100_000)
            for item in found:
                item["history"] = history_of(db, room, item["id"])
            return {"format": 1, "agent": agent, "memories": found}

    def history_of(db, room, mid):
        return rows(
            db,
            """select version,content,state,confidence,approved,author,note,created
            from agent_memory_versions where room=%s and memory=%s order by version""",
            (room, mid),
        )

    @router.get("/{mid}/history")
    def history(mid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            opened(db, room, actor, mid)
            return history_of(db, room, mid)

    @router.post("", status_code=201)
    def write(body: Written, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            allowed(db, room, actor, body.agent)
            if body.category == "team":
                raise HTTPException(422, "Write to /shared-memory for every agent.")
            if (body.category == "working") != (body.task is not None):
                raise HTTPException(422, "Working memory, and only that, needs a task.")
            sure = body.state == "verified"
            try:
                mid = record(
                    db,
                    room,
                    actor,
                    source={"kind": "person", "person": actor},
                    approved=True,
                    verifier=actor if sure else None,
                    verified=datetime.now(UTC) if sure else None,
                    review=body.review,
                    **body.model_dump(
                        include={
                            "agent",
                            "category",
                            "content",
                            "state",
                            "confidence",
                            "task",
                        }
                    ),
                )
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
            if body.expires:
                db.execute(
                    "update agent_memories set expires=%s where room=%s and id=%s",
                    (body.expires, room, mid),
                )
            item = load(db, room, mid)
            told(db, room, actor, "written", item)
            return item

    @router.put("/{mid}")
    def correct(mid: UUID, body: Correction, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            item = opened(db, room, actor, mid, body.version)
            values = body.model_dump(exclude={"version", "note"}, exclude_unset=True)
            values = {
                name: value
                for name, value in values.items()
                if value is not None or name in ("expires", "review")
            }
            if not values:
                raise HTTPException(422, "Nothing to change.")
            if item["state"] == "superseded" or (
                item["state"] == "rejected" and "state" not in values
            ):
                raise HTTPException(409, "This memory is no longer in use.")
            if values.get("content") or values.get("state"):
                # New words need a new look. The person who writes them decides.
                state = values.setdefault("state", item["state"])
                sure = state == "verified"
                values.update(
                    approved=True,
                    verifier=actor if sure else None,
                    verified=datetime.now(UTC) if sure else None,
                )
            change(db, room, mid, actor, body.note, **values)
            told(db, room, actor, "corrected", item)
            return load(db, room, mid)

    @router.post("/{mid}/decision")
    def decide(mid: UUID, body: Decision, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            item = opened(db, room, actor, mid, body.version)
            settle(db, room, item, actor, body)
            told(db, room, actor, body.decision, item)
            return load(db, room, mid)

    @router.delete("/{mid}")
    def forget(mid: UUID, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            item = opened(db, room, actor, mid)
            db.execute(
                "delete from agent_memories where room=%s and id=%s", (room, mid)
            )
            told(db, room, actor, "deleted", item)
            return {"deleted": True}

    return router


__all__ = ["NewMemory", "experience", "recall", "remember", "routes", "used"]
