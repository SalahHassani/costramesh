"""Durable background model dispatch and recovery with fenced job leases."""

import asyncio
import logging
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from agents import (
    agent_runtime,
    conversations,
    gateway,
    generation,
    isolated_tools,
    ledger,
    model_adapters,
    tool_runtime,
    worker_status,
)
from agents.agent_registry import provider_secret
from knowledge import knowledge_index
from missions import artifact_checks, orchestration, planning, workspaces

SCHEMA = """
create table generation_jobs(
 room bigint not null, run uuid not null, revision int not null, actor_digest bytea not null,
 credential_digest bytea, context jsonb not null, attempts int not null default 0,
 lease uuid, expires timestamptz, primary key(room,run),
 foreign key(room,run) references generation_runs(room,id) on delete cascade);
create index generation_job_due on generation_jobs(expires,room);
update generation_runs set state='indeterminate'
 where state='running' and route->>'provider'<>'deterministic';
update generation_runs set state='cancelled' where state='running';
"""
LOG = logging.getLogger(__name__)


@dataclass
class Job:
    room: int
    run: UUID
    lease: UUID
    route: dict
    context: dict
    secret: str


def authorized(db, room, run, policy):
    row = db.execute(
        """select a.name,a.powers,a.role,r.security,k.digest,g.revision,g.name,g.id,c.id,
                  j.actor_digest,j.revision,j.credential_digest,sha256(secret.ciphertext),
                  coalesce(j.context->>'intent','reply')
        from generation_runs gr join generation_jobs j on gr.room=j.room and gr.id=j.run
        join rooms r on r.id=gr.room
        join conversations c on c.room=gr.room and c.id=gr.conversation and c.owner=gr.actor
        join agents g on g.room=gr.room and g.id=gr.agent and g.owner=gr.actor
        join conversation_agents ca on ca.room=c.room and ca.conversation=c.id and ca.agent=g.id
        left join agent_credentials secret on secret.room=g.room and secret.agent=g.id
        join assignments a on a.room=r.id and a.name=c.owner
        join member_keys k on k.room=a.room and k.name=a.name
        where gr.room=%s and gr.id=%s and a.human and k.expires>now() and r.expires>now()
          and (case when j.context->>'intent'='mission_plan'
              then g.shared and g.config->'permissions' ? 'task.plan'
              else g.config->'permissions' ? 'conversation.reply' end)""",
        (room, run),
    ).fetchone()
    if (
        row
        and row[4] == row[9]
        and row[5] == row[10]
        and row[11] == row[12]
        and policy.check(
            row[:4],
            "mission.manage" if row[13] == "mission_plan" else "studio.write",
            room,
        )
    ):
        return row[6:9]
    return None


def finalize(db, room, run, state, receipt, sent=True):
    charged = (
        receipt.get("input_tokens", 0) + receipt.get("output_tokens", 0)
        if "input_tokens" in receipt
        else None
    )
    agent, route = db.execute(
        """update generation_runs set state=%s,receipt=%s,
          charged_tokens=coalesce(%s,case when %s then reserved_tokens end)
        where room=%s and id=%s returning agent,route""",
        (
            state,
            Jsonb(receipt),
            charged,
            receipt.get("usage") == "not reported",
            room,
            run,
        ),
    ).fetchone()
    if sent:
        ledger.record(db, room, f"reply:{run}", agent, receipt, route)
    else:
        ledger.unused(db, room, f"reply:{run}")
    db.execute("delete from generation_jobs where room=%s and run=%s", (room, run))


def claim(store, policy):
    with store.connect() as db:
        candidates = db.execute(
            """select j.room,j.run from generation_jobs j join generation_runs gr
                 on gr.room=j.room and gr.id=j.run
            where (j.expires is null or j.expires<=clock_timestamp())
              and (j.context->>'intent' is distinct from 'mission_plan'
                or not exists(select 1 from primary_missions h where h.room=j.room and h.halted))
            order by gr.created,j.run limit 32"""
        ).fetchall()
        for room, rid in candidates:
            if not db.execute(
                "select 1 from rooms where id=%s for update skip locked", (room,)
            ).fetchone():
                continue
            row = db.execute(
                """select j.context,j.attempts,gr.route,gr.agent
                from generation_jobs j join generation_runs gr on gr.room=j.room and gr.id=j.run
                where j.room=%s and j.run=%s and (j.expires is null or j.expires<=clock_timestamp())""",
                (room, rid),
            ).fetchone()
            if not row:
                return None
            context, attempts, route, agent = row
            provider = route["provider"]
            if attempts and provider != "deterministic":
                finalize(
                    db,
                    room,
                    rid,
                    "indeterminate",
                    {"reason": "worker interrupted after dispatch"},
                )
                return None
            if attempts >= 2 or not authorized(db, room, rid, policy):
                finalize(
                    db,
                    room,
                    rid,
                    "cancelled",
                    {"reason": "dispatch authorization expired"},
                    sent=False,
                )
                return None
            try:
                secret = (
                    provider_secret(db, room, agent, provider)
                    if provider in ("openai", "anthropic")
                    else ""
                )
            except HTTPException:
                finalize(
                    db,
                    room,
                    rid,
                    "failed",
                    {"reason": "provider credential unavailable"},
                    sent=False,
                )
                return None
            lease = uuid4()
            db.execute(
                """update generation_jobs set lease=%s,attempts=attempts+1,
                   expires=clock_timestamp()+make_interval(secs=>%s)
                   where room=%s and run=%s""",
                (lease, model_adapters.lease_seconds(), room, rid),
            )
            db.execute(
                "update generation_runs set state='running' where room=%s and id=%s",
                (room, rid),
            )
            return Job(room, rid, lease, route, context, secret)
    return None


def finish(store, policy, job, state, text, receipt):
    with store.connect() as db:
        room, rid = job.room, job.run
        if not db.execute(
            "select 1 from rooms where id=%s for update", (room,)
        ).fetchone():
            return
        if not db.execute(
            """select 1 from generation_jobs where room=%s and run=%s and lease=%s
               and expires>clock_timestamp()""",
            (room, rid, job.lease),
        ).fetchone():
            return
        access = authorized(db, room, rid, policy)
        if not access and state != "indeterminate":
            state = "cancelled"
        if state == "incomplete":
            why = model_adapters.cut_reason(receipt["stop"])
            receipt["reason"] = why + " The answer is incomplete."
        # A cut plan is never published. A cut reply is shown, and says that it is cut.
        if access and (
            state == "completed"
            or (
                state == "incomplete"
                and text.strip()
                and job.context.get("intent") != "mission_plan"
            )
        ):
            if state == "incomplete":
                text += f"\n\n[Incomplete. {why}]"
            if job.context.get("intent") == "mission_plan":
                try:
                    with db.transaction():
                        receipt["proposal"] = orchestration.publish_plan(
                            db, room, rid, text
                        )
                except (ValueError, HTTPException):
                    state = "failed"
                    receipt["reason"] = "The plan was invalid or its objective changed."
            else:
                name, _, cid = access
                receipt["cursor"] = conversations.append(
                    db, room, cid, "agent:" + name, str(rid), "assistant", text
                )
        # Without tokens a failure means that every model refused the request.
        sent = state != "failed" or "input_tokens" in receipt
        finalize(db, room, rid, state, receipt, sent)


def reap_task_leases(store):
    with store.connect() as db:
        room = db.execute(
            """select r.id from rooms r where exists(
                select 1 from work_leases l where l.room=r.id and l.expires<=clock_timestamp()
                and not exists(select 1 from agent_runs a where a.room=l.room and a.work_token=l.token))
            order by r.id limit 1 for update of r skip locked"""
        ).fetchone()
        if room:
            planning.expire_leases(db, room[0])


def gate(store, policy, job):
    def check(db):
        # Each request, also one to a fallback model, gets the whole lease.
        return db.execute(
            """update generation_jobs
              set expires=clock_timestamp()+make_interval(secs=>%s)
              where room=%s and run=%s and lease=%s and expires>clock_timestamp()
              returning 1""",
            (model_adapters.lease_seconds(), job.room, job.run, job.lease),
        ).fetchone() and authorized(db, job.room, job.run, policy)

    reserved = 0
    with store.connect() as db:
        row = db.execute(
            "select reserved_tokens from generation_runs where room=%s and id=%s",
            (job.room, job.run),
        ).fetchone()
        if row:
            reserved = row[0]
    return generation.calls(
        store,
        job.room,
        f"reply:{job.run}",
        job.route,
        reserved,
        job.context["limit"],
        check,
    )


def dispatch_reply(store, policy):
    job = claim(store, policy)
    if not job:
        return False
    started = monotonic()
    state, text, receipt = generation.run_model(
        job.route,
        job.secret,
        job.context["system"],
        job.context["messages"],
        job.context["limit"],
        gate(store, policy, job),
    )
    receipt["latency_ms"] = round((monotonic() - started) * 1000)
    finish(store, policy, job, state, text, receipt)
    return True


def step(store, policy, start):
    reap_task_leases(store)
    gateway.reap(store)
    gateway.missed(store)
    orchestration.failover(store)
    queues = (
        lambda: dispatch_reply(store, policy),
        lambda: agent_runtime.dispatch(store, policy),
        lambda: tool_runtime.dispatch(store, policy),
        lambda: workspaces.dispatch(store, policy),
        lambda: artifact_checks.dispatch(store, policy),
        lambda: isolated_tools.dispatch(store, policy),
        lambda: knowledge_index.consolidate(store),
    )
    offset = start % len(queues)
    return any(run() for run in (*queues[offset:], *queues[:offset]))


async def lane(store, policy, stop, start):
    idle_delay = 0.25
    while not stop.is_set():
        try:
            start += 1
            if await asyncio.to_thread(step, store, policy, start):
                idle_delay = 0.25
                continue
        except psycopg.Error:
            LOG.warning("Background queue is temporarily unavailable.")
        except Exception as error:  # noqa: BLE001
            # One bad job must not stop the lane. Its lease decides what happens next.
            # Log the type only, because messages can quote private input.
            LOG.error("Background job failed: %s", type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=idle_delay)
        except TimeoutError:
            idle_delay = min(idle_delay * 2, 1.0)


async def run(store, policy, stop, concurrency=2, worker_kind="embedded"):
    heartbeat_stop = asyncio.Event()
    async with asyncio.TaskGroup() as service:
        service.create_task(
            worker_status.pulse(store, heartbeat_stop, worker_kind, concurrency)
        )
        try:
            async with asyncio.TaskGroup() as workers:
                for offset in range(concurrency):
                    workers.create_task(lane(store, policy, stop, offset))
        finally:
            heartbeat_stop.set()
