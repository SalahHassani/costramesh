"""Task transitions run inside the caller's locked sandbox transaction."""

from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from agents import wake
from missions import stages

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
        result.extend(["submit", "block", "handoff", "progress"])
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
                    "select 1 from task_recipients where room=%s and name=%s",
                    (room, value),
                ).fetchone()
            ):
                raise ValueError(
                    "Choose another participant with active access to work on tasks."
                )
            t["assignee"] = value
        elif action == "claim":
            t["assignee"] = name
        elif action == "decline":
            t["assignee"] = None
        elif action == "progress":
            percent, sep, partial = value.partition(" ")
            if (
                not percent.isascii()
                or not percent.isdigit()
                or len(percent) > 2
                or not sep
                or not partial.strip()
            ):
                raise ValueError("Enter 0–99 followed by a space and a partial result.")
            if int(percent) < t.get("progress", 0):
                raise ValueError("Progress cannot decrease within an attempt.")
            t.update(progress=int(percent), partial=partial.strip())
        elif action in ("block", "revise", "submit"):
            if not value:
                raise ValueError("Include a result or explanation.")
            t["result" if action == "submit" else "note"] = value
        t["status"] = {
            "progress": "active",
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
        if action in ("revise", "handoff", "decline", "submit", "cancel"):
            t.pop("progress", None)
            t.pop("partial", None)
        t["revision"] += 1
        db.execute(
            "update tasks set body=%s,updated=now() where room=%s and id=%s",
            (Jsonb(t), room, tid),
        )
    db.execute(
        "insert into task_requests values(%s,%s,%s,%s)", (room, name, cmd.key, tid)
    )
    if action in ("cancel", "approve", "handoff", "decline", "revise"):
        db.execute("delete from code_leases where room=%s and task=%s", (room, tid))
    event = db.execute(
        "insert into task_events(room,task_id,actor,action,body) values(%s,%s,%s,%s,%s) returning cursor",
        (room, tid, name, action, Jsonb(t)),
    ).fetchone()
    if action in ("offer", "handoff", "revise"):
        wake.enqueue(db, room, [t["assignee"]], "task", event[0])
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
            "stage": stages.BOARD[body["status"]],
            "created": created.isoformat(),
            "updated": updated.isoformat(),
        }
        for tid, body, created, updated in rows
    ]


def retire(db, room, actor, tid, revision, key):
    """End a board task whose work goes on as the mission task `key`."""
    row = db.execute(
        "select body from tasks where room=%s and id=%s", (room, tid)
    ).fetchone()
    task = row[0] if row else None
    if (
        not task
        or task["revision"] != revision
        or task["status"] in ("done", "cancelled")
    ):
        raise HTTPException(409, "The board task changed. Look at it again.")
    task.update(
        status="cancelled",
        note=f"Moved to mission task {key}.",
        revision=revision + 1,
    )
    task.pop("progress", None)
    task.pop("partial", None)
    db.execute(
        "update tasks set body=%s,updated=now() where room=%s and id=%s",
        (Jsonb(task), room, tid),
    )
    db.execute("delete from code_leases where room=%s and task=%s", (room, tid))
    db.execute(
        "insert into task_events(room,task_id,actor,action,body) values(%s,%s,%s,%s,%s)",
        (room, tid, actor, "cancel", Jsonb(task)),
    )
    # Open pages read the board again when its version moves.
    db.execute("update rooms set board_version=board_version+1 where id=%s", (room,))
