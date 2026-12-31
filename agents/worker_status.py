"""Shared worker liveness without exposing room contents or credentials."""

import asyncio
import logging
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Header

from security.access_control import protected

LOG = logging.getLogger(__name__)
SCHEMA = """
create table worker_heartbeats(
 id uuid primary key, kind text not null check(kind in ('embedded','standalone')),
 concurrency int not null check(concurrency between 1 and 8),
 seen timestamptz not null default clock_timestamp());
create index worker_heartbeats_seen on worker_heartbeats(seen);
"""
HEARTBEAT_SECONDS = 5


def heartbeat(store, worker_id, kind, concurrency):
    with store.connect() as db:
        db.execute(
            """insert into worker_heartbeats(id,kind,concurrency) values(%s,%s,%s)
            on conflict(id) do update set seen=clock_timestamp()""",
            (worker_id, kind, concurrency),
        )
        db.execute(
            "delete from worker_heartbeats where seen<clock_timestamp()-interval '1 day'"
        )


def retire(store, worker_id):
    with store.connect() as db:
        db.execute("delete from worker_heartbeats where id=%s", (worker_id,))


def capacity(db):
    row = db.execute(
        """select count(*),coalesce(sum(concurrency),0) from worker_heartbeats
        where seen>clock_timestamp()-interval '20 seconds'"""
    ).fetchone()
    return {"ready": bool(row[0]), "workers": row[0], "lanes": row[1]}


async def pulse(store, stop, kind, concurrency):
    worker_id = uuid4()
    try:
        while not stop.is_set():
            try:
                await asyncio.to_thread(heartbeat, store, worker_id, kind, concurrency)
            except psycopg.Error:
                LOG.warning("Worker heartbeat could not reach PostgreSQL.")
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                pass
    finally:
        try:
            await asyncio.to_thread(retire, store, worker_id)
        except psycopg.Error:
            LOG.warning("Worker heartbeat will expire in PostgreSQL.")


def room_queue(db, room):
    rows = db.execute(
        """select family,state,count(*) from (
          select 'model replies' as family,state from generation_runs where room=%s
           and state in ('queued','running','indeterminate')
          union all
          select 'agent runs',state from agent_runs where room=%s
           and state in ('ready','running','waiting_for_tool','indeterminate')
          union all
          select 'artifact checks',state from artifact_checks where room=%s
           and state in ('queued','running')
        ) work group by family,state order by family,state""",
        (room, room, room),
    ).fetchall()
    return [
        {"family": family, "state": state, "count": count}
        for family, state, count in rows
    ]


def routes(access):
    router = APIRouter(prefix="/runtime")

    @router.get("/health")
    def readiness(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return {**capacity(db), "queue": room_queue(db, room)}

    return router
