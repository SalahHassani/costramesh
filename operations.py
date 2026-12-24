"""Mission stop, mission acceptance and operational state without private content."""

import hashlib
import json
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import planning
import worker_status
from access_control import protected

SCHEMA = """
alter table primary_missions add column halted boolean not null default false;
alter table primary_missions add column accepted_revision int;
alter table primary_missions add column accepted_by text;
alter table primary_missions add column accepted_note text;
"""
# What a person accepted, written down once and never edited, so that later changes to
# tasks and files do not rewrite history. Reopening only adds the time.
DECISIONS = """
create table mission_acceptances(
 room bigint not null references rooms on delete cascade, id uuid not null,
 revision int not null, digest text not null, manifest jsonb not null,
 actor text not null, note text not null,
 created timestamptz not null default clock_timestamp(), reopened timestamptz,
 primary key(room,id));
create index mission_acceptance_revision on mission_acceptances(room,revision,created);
create function reopen_mission() returns trigger language plpgsql as $$ begin
 update mission_acceptances set reopened=clock_timestamp()
   where room=new.room and revision=old.accepted_revision and reopened is null;
 return null; end $$;
create trigger reopen_mission after update of accepted_revision on primary_missions
 for each row when (old.accepted_revision is not null
   and new.accepted_revision is distinct from old.accepted_revision
   and old.accepted_revision=new.revision)
 execute function reopen_mission();
-- A task that loses its acceptance takes the acceptance of the mission with it.
create function reopen_with_task() returns trigger language plpgsql as $$ begin
 update primary_missions set accepted_revision=null
   where room=new.room and accepted_revision is not null;
 return null; end $$;
create trigger reopen_with_task after update of status,accepted on work_tasks
 for each row when (old.accepted is not null and new.accepted is null)
 execute function reopen_with_task();
"""
QUEUE_LIMIT = 100


def manifest(db, room, mission, tasks):
    """The exact versions that a decision is about. It holds no time, so the same state
    always gives the same digest."""
    from agent_runtime import deliverables

    entries = []
    for task in sorted(tasks, key=lambda row: row["key"]):
        key = task["key"]
        entries.append(
            {
                "task": key,
                "title": task["title"],
                "state": task["status"],
                "revision": task["revision"],
                "result": hashlib.sha256((task["result"] or "").encode()).hexdigest(),
                "accepted_by": task["accepted"],
                **handed_in(db, room, key),
                **deliverables(db, room, key),
                "checks": [
                    {"id": str(cid), "file": file, "version": version, "state": state}
                    for cid, file, version, state in db.execute(
                        """select id,file,version,state from artifact_checks
                        where room=%s and task=%s order by created,id""",
                        (room, key),
                    )
                ],
                "reviews": [
                    {"id": str(rid), "verdict": verdict, "resolution": resolution}
                    for rid, verdict, resolution in db.execute(
                        """select id,verdict,resolution from agent_reviews
                        where room=%s and task=%s order by created,id""",
                        (room, key),
                    )
                ],
            }
        )
    return {
        "mission": mission["revision"],
        "objective": mission["objective"],
        "tasks": entries,
    }


def handed_in(db, room, key):
    """Files that a result without a run named in its event."""
    row = db.execute(
        """select payload->'files' from work_events where room=%s and task=%s
        and kind='task.completed' and payload ? 'files' order by cursor desc limit 1""",
        (room, key),
    ).fetchone()
    return {"files": row[0]} if row and row[0] else {}


def decision(row):
    did, digest, actor, created = row
    return {
        "accepted": True,
        "decision": did,
        "digest": digest,
        "by": actor,
        "at": created,
    }


class Stop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    halted: bool


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    note: str = Field(default="", max_length=2000)


def room_state(db, room):
    """Counts and identifiers only. Never return prompts, messages or file content."""

    def counts(table):
        return dict(
            db.execute(
                f"select state,count(*) from {table} where room=%s group by state",
                (room,),
            ).fetchall()
        )

    stalled = [
        str(row[0])
        for row in db.execute(
            """select id from agent_runs where room=%s and ((state='running' and deadline<=clock_timestamp())
              or state='indeterminate') order by created limit 50""",
            (room,),
        )
    ]
    storage = db.execute(
        """select coalesce((select sum(octet_length(content)) from versions where room=%s),0)
          +coalesce((select sum(octet_length(content)) from code_blobs where room=%s),0)""",
        (room, room),
    ).fetchone()[0]
    return {
        **worker_status.capacity(db),
        "agent_runs": counts("agent_runs"),
        "tool_executions": counts("tool_executions"),
        "workspace_checks": counts("workspace_checks"),
        "artifact_checks": counts("artifact_checks"),
        "stalled_runs": stalled,
        "storage_bytes": int(storage),
    }


def admit(db, room):
    """Apply backpressure before a room fills the shared worker queue."""
    if (
        db.execute(
            "select count(*) from agent_runs where room=%s and state in ('ready','running','waiting_for_tool')",
            (room,),
        ).fetchone()[0]
        >= QUEUE_LIMIT
    ):
        raise HTTPException(429, "The sandbox already has too many queued runs.")


def routes(access):
    router = APIRouter(prefix="/operations")

    @router.get("/state")
    def state(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            row = db.execute(
                """select halted,accepted_revision=revision,accepted_by from primary_missions
                where room=%s""",
                (room,),
            ).fetchone()
            return {
                **room_state(db, room),
                "halted": bool(row and row[0]),
                "mission_accepted": bool(row and row[1]),
                "accepted_by": row[2] if row and row[1] else None,
            }

    @router.put("/stop")
    def stop(body: Stop, authorization: str = Header()):
        """Stop new steps and tool calls. A model call in progress may still finish."""
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            if not db.execute(
                "update primary_missions set halted=%s where room=%s returning room",
                (body.halted, room),
            ).fetchone():
                raise HTTPException(409, "Set the mission first.")
            planning.event(
                db,
                room,
                None,
                actor,
                "mission.halted" if body.halted else "mission.resumed",
            )
            return {"halted": body.halted}

    @router.post("/accept")
    def accept(body: Acceptance, authorization: str = Header()):
        """Finished tasks do not finish a mission. A person does."""
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            mission = planning.mission(db, room)
            if not mission or mission["revision"] != body.revision:
                current = mission["revision"] if mission else 0
                raise HTTPException(
                    409,
                    f"Reload the current objective. It is at revision {current}.",
                )
            rows = planning.task_rows(db, room)
            if not rows or any(
                row["status"] not in ("completed", "cancelled") for row in rows
            ):
                raise HTTPException(409, "Some mission tasks are not finished.")
            open_results = [
                row["key"]
                for row in rows
                if row["status"] == "completed" and not row["accepted"]
            ]
            if open_results:
                raise HTTPException(
                    409,
                    "Nobody has accepted the results of: "
                    + ", ".join(open_results[:10]),
                )
            # Accepted before decisions were recorded: that one stands, with its own time.
            old = db.execute(
                """select m.accepted_by,(select max(e.created) from work_events e
                    where e.room=m.room and e.kind='mission.completed'
                      and (e.payload->>'revision')::int=m.revision)
                from primary_missions m where m.room=%s and m.accepted_revision=m.revision
                  and not exists(select 1 from mission_acceptances d where d.room=m.room
                    and d.revision=m.revision and d.reopened is null)""",
                (room,),
            ).fetchone()
            if old:
                return decision((None, None, *old))
            found = manifest(db, room, mission, rows)
            digest = hashlib.sha256(
                json.dumps(found, sort_keys=True, default=str).encode()
            ).hexdigest()
            # A second approver, or a repeat after a lost answer, gets the first decision.
            earlier = db.execute(
                """select d.id,d.digest,d.actor,d.created from mission_acceptances d
                join primary_missions m on m.room=d.room and m.accepted_revision=d.revision
                where d.room=%s and d.reopened is null order by d.created desc limit 1""",
                (room,),
            ).fetchone()
            if earlier and earlier[1] == digest:
                return decision(earlier)
            if earlier:
                raise HTTPException(
                    409,
                    "The mission was accepted in another state. Reopen it first.",
                )
            did = uuid4()
            made = db.execute(
                """insert into mission_acceptances(room,id,revision,digest,manifest,actor,note)
                values(%s,%s,%s,%s,%s,%s,%s) returning id,digest,actor,created""",
                (room, did, body.revision, digest, Jsonb(found), actor, body.note),
            ).fetchone()
            db.execute(
                """update primary_missions set accepted_revision=revision,accepted_by=%s,
                accepted_note=%s where room=%s""",
                (actor, body.note, room),
            )
            planning.event(
                db,
                room,
                None,
                actor,
                "mission.completed",
                revision=body.revision,
                decision=str(did),
            )
            return decision(made)

    return router
