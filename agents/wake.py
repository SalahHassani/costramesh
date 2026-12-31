"""Transactional, opt-in wake signals to one operator-configured loopback listener."""

import asyncio
import hmac
import json
import logging
import os
import time
from uuid import uuid4

import httpx
import psycopg
from fastapi import APIRouter, Header, HTTPException

SCHEMA = """
update assignments a set powers=array_append(a.powers,'wake.manage') from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('wake.manage'=any(a.powers));
create table if not exists wake_subscriptions(
 room bigint, name text, channel text unique not null, destination text not null,
 primary key(room,name),foreign key(room,name) references member_keys on delete cascade);
create table if not exists wake_queue(
 id text primary key, channel text references wake_subscriptions(channel) on delete cascade,
 kind text not null, cursor bigint not null, attempts int not null default 0,
 due timestamptz not null default now(), unique(channel,kind,cursor));
create index if not exists wake_ready on wake_queue(due) where attempts<5;
"""


def configuration():
    key = os.getenv("MESH_WAKE_SECRET", "").encode()
    port = os.getenv("MESH_WAKE_PORT", "")
    if (
        len(key) < 32
        or not port.isascii()
        or not port.isdigit()
        or len(port) > 5
        or not 1024 <= int(port) <= 65535
    ):
        return None
    return (
        f"http://127.0.0.1:{port}/wake",
        key,
        hmac.digest(key, port.encode(), "sha256").hex(),
    )


def routes(access):
    router = APIRouter()

    @router.post("/wake")
    def subscribe(authorization: str = Header()):
        with access(authorization, "wake.manage") as (db, room, name):
            settings = configuration()
            if not settings:
                raise HTTPException(
                    503, "The operator has not configured a wake listener."
                )
            if not db.execute(
                """select 1 from assignments a join rooms r on r.id=a.room
                where room=%s and name=%s and not human and security='key'""",
                (room, name),
            ).fetchone():
                raise HTTPException(403, "Protected agents only")
            db.execute(
                "delete from wake_subscriptions where room=%s and name=%s and destination<>%s",
                (room, name, settings[2]),
            )
            channel = db.execute(
                """insert into wake_subscriptions values(%s,%s,%s,%s)
                on conflict(room,name) do update set name=excluded.name returning channel""",
                (room, name, uuid4().hex, settings[2]),
            ).fetchone()[0]
            return {"channel": channel}

    @router.delete("/wake")
    def unsubscribe(authorization: str = Header()):
        with access(authorization, "wake.manage") as (db, room, name):
            db.execute(
                "delete from wake_subscriptions where room=%s and name=%s", (room, name)
            )
            return {"subscribed": False}

    return router


def enqueue(db, room, names, kind, cursor):
    if not names:
        return
    db.execute(
        """insert into wake_queue(id,channel,kind,cursor)
        select gen_random_uuid()::text,channel,%s,%s from wake_subscriptions
        where room=%s and name=any(%s) on conflict do nothing""",
        (kind, cursor, room, list(names)),
    )


def dispatch(store, policy, settings):
    url, key, destination = settings
    with store.connect() as db:
        row = db.execute(
            """select q.id,q.channel,q.kind,q.cursor,s.room,a.name,a.powers,a.role,r.security,
            least(r.expires,k.expires)>clock_timestamp() from wake_queue q
            join wake_subscriptions s using(channel) join assignments a using(room,name)
            join member_keys k using(room,name) join rooms r on r.id=s.room
            where q.attempts<5 and q.due<=now() and s.destination=%s
            order by q.due,q.cursor limit 1 for update of q skip locked""",
            (destination,),
        ).fetchone()
        if not row:
            return False
        uid, channel, kind, cursor, room, *rest = row
        actor = tuple(rest[:4])
        required = "task.read" if kind == "task" else "read"
        if (
            not rest[4]
            or not policy.check(actor, "wake.manage", room)
            or not policy.check(actor, required, room)
        ):
            db.execute("delete from wake_queue where id=%s", (uid,))
            return True
        db.execute(
            """update wake_queue set attempts=attempts+1,
            due=now()+interval '1 second'*(2^attempts) where id=%s""",
            (uid,),
        )
    body = json.dumps(
        {
            "id": uid,
            "channel": channel,
            "kind": kind,
            "cursor": cursor,
            "at": int(time.time()),
        },
        separators=(",", ":"),
    ).encode()
    headers = {
        "Content-Type": "application/json",
        "X-Mesh-Wake": hmac.digest(key, body, "sha256").hex(),
    }
    try:
        with (
            httpx.Client(timeout=2, trust_env=False, follow_redirects=False) as client,
            client.stream("POST", url, content=body, headers=headers) as res,
        ):
            res.raise_for_status()
    except httpx.HTTPError:
        logging.getLogger(__name__).warning("Wake delivery deferred for %s", uid)
    else:
        with store.connect() as db:
            db.execute("delete from wake_queue where id=%s", (uid,))
    return True


async def run(store, policy):
    settings = configuration()
    if not settings:
        return
    while True:
        try:
            if await asyncio.to_thread(dispatch, store, policy, settings):
                continue
        except psycopg.Error:
            logging.getLogger(__name__).warning("Wake queue unavailable")
        await asyncio.sleep(0.5)
