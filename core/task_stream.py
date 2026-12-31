"""One-shot long polls. Database cursors, not notices, establish order."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Header, Query

from core.events import history as epoch
from core.events import news

SCHEMA = """
create table if not exists task_events(
 cursor bigserial primary key, room bigint not null, task_id text not null,
 actor text not null, action text not null, body jsonb not null, at timestamptz default now(),
 foreign key(room,task_id) references tasks on delete cascade);
create index if not exists task_stream_room on task_events(room,cursor);
create index if not exists task_stream_one on task_events(room,task_id,cursor);
update assignments a set powers=array_append(a.powers,'task.progress') from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('task.progress'=any(a.powers));
"""


def routes(access, find, messages):
    router = APIRouter()

    @router.get("/wait/{kind}")
    async def wait(
        kind: Literal["task", "mention"],
        authorization: str = Header(),
        after: int = Query(default=0, ge=0, lt=2**63),
        seconds: float = Query(default=10, ge=0, le=30),
        task_id: str = Query(default="", max_length=64),
        history: str = Query(default="", max_length=36),
    ):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        session = await asyncio.to_thread(find, authorization)
        invite = session.sandbox_id if session else ""

        def read(cursor):
            with access(authorization, "task.read" if kind == "task" else "read") as (
                db,
                room,
                name,
            ):
                if kind == "task":
                    row = db.execute(
                        """select cursor,task_id,actor,action,body,at from task_events
                        where room=%s and cursor>%s and (%s='' or task_id=%s) order by cursor limit 1""",
                        (room, cursor, task_id, task_id),
                    ).fetchone()
                    if row:
                        n, tid, actor, action, body, at = row
                        return (
                            {
                                "cursor": n,
                                "actor": actor,
                                "action": action,
                                "task": {"id": tid, **body},
                                "at": at,
                            },
                            n,
                            False,
                        )
                    return None, cursor, False
                # One look at all that is there, however far the mention is.
                found = db.execute(
                    """select min(id) from messages where room=%s and id>%s
                    and name<>%s and body ~ %s""",
                    (room, cursor, name, "@" + name + "([^[:alnum:]_-]|$)"),
                ).fetchone()[0]
                if found:
                    return messages(db, room, found - 1)[0], found, False
                return None, cursor, False

        def stale():
            with access(authorization, "read") as (db, _, _name):
                current = epoch(db)
            if current != history:
                return {"type": "reset", "cursor": 0, "history": current}
            return None

        if history and (reset := await asyncio.to_thread(stale)):
            return reset
        while True:
            known = news.changes[invite]
            result, after, more = await asyncio.to_thread(read, after)
            if result or loop.time() >= deadline:
                return result
            if not more and known == news.changes[invite]:
                await news.wait(invite, min(4, deadline - loop.time()))

    return router
