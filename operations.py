"""Mission stop, mission acceptance and operational state without private content."""

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import planning
import worker_status
from coding import protected

SCHEMA = """
alter table primary_missions add column halted boolean not null default false;
alter table primary_missions add column accepted_revision int;
alter table primary_missions add column accepted_by text;
alter table primary_missions add column accepted_note text;
"""
QUEUE_LIMIT = 100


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
                raise HTTPException(409, "Reload the current objective.")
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
            db.execute(
                """update primary_missions set accepted_revision=revision,accepted_by=%s,
                accepted_note=%s where room=%s""",
                (actor, body.note, room),
            )
            planning.event(
                db, room, None, actor, "mission.completed", revision=body.revision
            )
            return {"accepted": True}

    return router
