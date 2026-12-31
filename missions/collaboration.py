"""Room memory, activity, and a deterministic task coordinator."""

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from core import api_state
from knowledge.resources import listing
from missions import tasks
from security import grants

SCHEMA = """
create table if not exists memory(
 id bigserial primary key, room bigint references rooms on delete cascade,
 author text, body text, source text, status text, reviewer text, created timestamptz default now());
create index if not exists room_activity on audit(room,actor,at desc);
create index if not exists room_posts on messages(room,name,sent desc);
"""


class Note(BaseModel):
    text: str = Field(max_length=2000, pattern=r"\S")
    source: str = Field(max_length=150, pattern=r"\S")
    kind: Literal["note", "fact"] = "note"


class Goal(BaseModel):
    goal: str = Field(max_length=120, pattern=r"\S")
    workers: list[str] = Field(max_length=3, default=[])


def routes(access, policy, audit):
    router = APIRouter()

    @router.get("/workspace")
    def workspace(authorization: str = Header()):
        with access(authorization, "workspace.read") as (db, room, actor):
            for action in (
                "resource.list",
                "memory.read",
                "activity.read",
                "assignment.read",
            ):
                if not policy.check(actor, action, room):
                    raise HTTPException(403)
            members = db.execute(
                "select name,role,powers,human from assignments where room=%s order by name",
                (room,),
            ).fetchall()
            notes = db.execute(
                "select id,author,body,source,status,reviewer,created from memory where room=%s order by id desc",
                (room,),
            ).fetchall()
            events = db.execute(
                "select actor,action,at from audit where room=%s order by at desc limit 100",
                (room,),
            ).fetchall()
            titles = dict(
                db.execute(
                    "select id,body->>'title' from tasks where room=%s", (room,)
                ).fetchall()
            )
            return {
                "members": [
                    {"name": n, "role": r, "powers": p, "human": h}
                    for n, r, p, h in members
                ],
                "memory": [
                    {
                        "id": i,
                        "author": a,
                        "text": t,
                        "source": s,
                        "status": st,
                        "reviewer": rev,
                        "created": c,
                    }
                    for i, a, t, s, st, rev, c in notes
                ],
                "activity": [
                    {
                        "name": a,
                        "action": action.split()[0],
                        "task": titles.get(action.partition(" ")[2]),
                        "at": at,
                    }
                    for a, action, at in events
                ],
                "files": listing(db, room, actor),
                "approvals": grants.queue(db, room, actor),
            }

    @router.post("/memory")
    def remember(note: Note, authorization: str = Header()):
        with access(authorization, "memory.write") as (db, room, actor):
            status = "proposed" if note.kind == "fact" else "note"
            row = db.execute(
                "insert into memory(room,author,body,source,status) values(%s,%s,%s,%s,%s) returning id",
                (room, actor, note.text, note.source, status),
            ).fetchone()
            return {"id": row[0], "status": status}

    @router.post("/memory/{mid}/approve")
    def approve(mid: int, authorization: str = Header()):
        with access(authorization, "memory.approve") as (db, room, actor):
            if not db.execute(
                "select 1 from assignments where room=%s and name=%s and human",
                (room, actor),
            ).fetchone():
                raise HTTPException(403, "A human participant must approve facts.")
            if not db.execute(
                "update memory set reviewer=%s,status='fact' where room=%s and id=%s and status='proposed'",
                (actor, room, mid),
            ).rowcount:
                raise HTTPException(409, "Proposal is no longer available.")
            return {"status": "fact"}

    @router.post("/plan")
    def plan(goal: Goal, authorization: str = Header()):
        with access(authorization, "plan") as (db, room, actor):
            workers = goal.workers or [
                n
                for (n,) in db.execute(
                    "select name from task_recipients where room=%s and name<>%s and role='worker' order by name limit 3",
                    (room, actor),
                )
            ]
            ids = []
            for i, stage in enumerate(
                ("Define acceptance criteria", "Build", "Verify and report")
            ):
                worker = workers[i % len(workers)] if workers else None
                if worker == actor or worker == "":
                    raise HTTPException(400, "Pick another participant.")
                tid = ""
                for action, value in [("create", stage + " · " + goal.goal)] + (
                    [("offer", worker)] if worker else []
                ):
                    if not policy.check(actor, "task." + action, room):
                        raise HTTPException(403)
                    try:
                        tid, _ = tasks.apply(
                            db,
                            room,
                            actor,
                            tasks.Command(
                                action=action,
                                value=value,
                                key=uuid4().hex,
                                id=tid,
                                revision=1,
                            ),
                        )
                    except ValueError as exc:
                        raise HTTPException(400, str(exc)) from exc
                    audit.write(db, room, actor, "task." + action + " " + tid)
                ids.append(tid)
            db.execute(
                "update rooms set board_version=board_version+1 where id=%s", (room,)
            )
            return {"ids": ids}

    return router


def guard(db, room, name, text=None):
    count = db.execute(
        """select count(*) from audit where room=%s and actor=%s and at>now()-interval '1 minute'
 and action not in ('join','resource.read')""",
        (room, name),
    ).fetchone()[0]
    if count >= api_state.member_writes():
        return "Too many changes. Wait a minute before retrying."
    if text is not None:
        recent = db.execute(
            """select body from messages where room=%s and name=%s
  and sent>now()-interval '30 seconds' order by id desc limit 2""",
            (room, name),
        ).fetchall()

        def normalize(s):
            return " ".join(s.casefold().split())

        if len(recent) == 2 and all(
            normalize(row[0]) == normalize(text) for row in recent
        ):
            return "Repeated message paused. Change the message or wait 30 seconds."
    return None
