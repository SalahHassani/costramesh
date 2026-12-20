"""Task transitions run inside the caller's locked sandbox transaction."""

from uuid import uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

SCHEMA = """
alter table rooms add column if not exists board_version bigint default 0;
create table if not exists tasks(
 room bigint references rooms on delete cascade,
 id text, body jsonb not null, created timestamptz default now(),
 updated timestamptz default now(), primary key(room,id));
create table if not exists task_requests(
 room bigint references rooms on delete cascade,
 actor text, nonce text, task_id text, primary key(room,actor,nonce));
"""


class Command(BaseModel):
    action: str = Field(max_length=32)
    key: str = Field(min_length=1, max_length=100)
    id: str = Field(default="", max_length=64)
    revision: int = 0
    value: str = Field(default="", max_length=4000)


def actions(t, name):
    status = t["status"]
    if status in ("done", "cancelled"):
        return []
    owner = t["owner"] == name
    worker = t["assignee"] == name
    result = []
    if status == "open":
        result.append("claim")
        if owner:
            result.append("offer")
    if status == "offered" and worker:
        result.extend(["accept", "decline"])
    if status == "active" and worker:
        result.extend(["submit", "block", "handoff"])
    if status == "blocked" and worker:
        result.extend(["resume", "handoff"])
    if status == "review" and owner:
        result.extend(["approve", "revise"])
    if owner:
        result.append("cancel")
    return result


def apply(db, room, name, cmd):
    previous = db.execute(
        "select task_id from task_requests where room=%s and actor=%s and nonce=%s",
        (room, name, cmd.key),
    ).fetchone()
    if previous:
        return previous[0], False
    value = cmd.value.strip()
    action = cmd.action
    if action == "create":
        if not 1 <= len(value) <= 160:
            raise ValueError("Use a title of 1–160 characters.")
        tid = uuid4().hex
        t = {
            "title": value,
            "owner": name,
            "assignee": None,
            "status": "open",
            "revision": 1,
            "result": "",
            "note": "",
        }
        db.execute(
            "insert into tasks(room,id,body) values(%s,%s,%s)", (room, tid, Jsonb(t))
        )
    else:
        tid = cmd.id
        row = db.execute(
            "select body from tasks where room=%s and id=%s", (room, tid)
        ).fetchone()
        if not row or row[0]["revision"] != cmd.revision:
            raise ValueError("Task unavailable or changed. Check the latest board.")
        t = row[0]
        if action not in actions(t, name):
            raise ValueError("That action is unavailable.")
        if action in ("offer", "handoff"):
            if (
                value == name
                or not db.execute(
                    "select 1 from task_recipients where room=%s and name=%s", (room, value)
                ).fetchone()
            ):
                raise ValueError("Choose another participant with active access to work on tasks.")
            t["assignee"] = value
        elif action == "claim":
            t["assignee"] = name
        elif action == "decline":
            t["assignee"] = None
        elif action in ("block", "revise", "submit"):
            if not value:
                raise ValueError("Include a result or explanation.")
            t["result" if action == "submit" else "note"] = value
        t["status"] = {
            "offer": "offered",
            "handoff": "offered",
            "claim": "active",
            "accept": "active",
            "decline": "open",
            "block": "blocked",
            "resume": "active",
            "submit": "review",
            "revise": "active",
            "approve": "done",
            "cancel": "cancelled",
        }[action]
        if action in ("resume", "submit"):
            t["note"] = ""
        t["revision"] += 1
        db.execute(
            "update tasks set body=%s,updated=now() where room=%s and id=%s",
            (Jsonb(t), room, tid),
        )
    db.execute(
        "insert into task_requests values(%s,%s,%s,%s)", (room, name, cmd.key, tid)
    )
    return tid, True


def snapshot(db, room, name):
    rows = db.execute(
        "select id,body,created,updated from tasks where room=%s order by created desc,id",
        (room,),
    )
    return [
        {
            "id": tid,
            **body,
            "actions": actions(body, name),
            "created": created.isoformat(),
            "updated": updated.isoformat(),
        }
        for tid, body, created, updated in rows
    ]
