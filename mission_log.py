"""Transactional room-local event stream. No execution during replay."""

from fastapi import HTTPException
from psycopg.types.json import Jsonb

SCHEMA = """
update assignments a set powers=array_append(a.powers,'mission.read') from rooms r where a.room=r.id and r.security='key' and not ('mission.read'=any(a.powers));
update assignments a set powers=array_append(a.powers,'mission.manage') from rooms r where a.room=r.id and r.security='key' and a.role='coordinator' and not ('mission.manage'=any(a.powers));
create table if not exists missions(
 room bigint references rooms on delete cascade, id text, owner text not null,
 nonce text not null, created timestamptz default now(), deadline timestamptz not null,
 primary key(room,id),unique(room,owner,nonce),
 foreign key(room,owner) references assignments(room,name) on delete cascade);
update assignments a set powers=a.powers || array['mission.inbox','mission.work'] from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('mission.work'=any(a.powers));
create table if not exists reader_jobs(
 room bigint, mission text, reader text, primary key(room,mission),
 foreign key(room,mission) references missions on delete cascade,
 foreign key(room,reader) references member_keys on delete cascade);
create table if not exists mission_events(
 room bigint, mission text, revision int, actor text not null, kind text not null,
 payload jsonb not null, at timestamptz default clock_timestamp(),
 primary key(room,mission,revision),
 foreign key(room,mission) references missions on delete cascade);
"""


def replay(events):
    state = {"revision": 0}
    for revision, patch in events:
        if revision != state["revision"] + 1:
            raise ValueError("Mission revision gap")
        state.update(patch, revision=revision)
    return state


def read(db, room, mid):
    return replay(
        db.execute(
            "select revision,payload from mission_events where room=%s and mission=%s order by revision",
            (room, mid),
        )
    )


def append(db, room, mid, actor, state, kind, **patch):
    revision = state["revision"] + 1
    db.execute(
        "insert into mission_events(room,mission,revision,actor,kind,payload) values(%s,%s,%s,%s,%s,%s)",
        (room, mid, revision, actor, kind, Jsonb(patch)),
    )
    state.update(patch, revision=revision)


def usage(state):
    entries = state.get("charges", {}).values()
    held = sum(e["bound"] for e in entries if "actual" not in e)
    used = sum(e.get("actual", 0) for e in entries)
    return {
        "held": held,
        "used": used,
        "calls": len(entries),
        "available": state["limit"] - held - used,
        "frozen": any(e.get("actual", 0) > e["bound"] for e in entries),
    }


def account(db, room, mid, request_id, amount, *, settle=False):
    """Internal meter only. A reconciler can settle even after cancellation."""
    if type(amount) is not int or amount < 0 or not request_id:
        raise ValueError("Invalid usage")
    row = db.execute(
        "select deadline>clock_timestamp() from missions where room=%s and id=%s for update",
        (room, mid),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    state = read(db, room, mid)
    entries = state.get("charges", {})
    current = entries.get(request_id, {})
    key = "actual" if settle else "bound"
    if key in current:
        if current[key] != amount:
            raise HTTPException(409, "Usage mismatch")
        return usage(state)
    totals = usage(state)
    if settle:
        if not current:
            raise HTTPException(409, "Missing reservation")
    elif (
        not row[0]
        or state["status"] != "active"
        or totals["frozen"]
        or totals["calls"] >= state["max_calls"]
        or amount > totals["available"]
    ):
        raise HTTPException(409, "Dispatch blocked")
    entries[request_id] = {**current, key: amount}
    append(
        db,
        room,
        mid,
        "system:meter",
        state,
        "usage.settled" if settle else "usage.held",
        charges=entries,
    )
    return usage(state)
