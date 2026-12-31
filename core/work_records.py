"""Reads and writes of work records that modules on every level need.

Nothing here may import a module of the application, apart from redaction.
"""

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from core import redaction


def event(db, room, task, actor, kind, **payload):
    db.execute(
        "insert into work_events(room,task,actor,kind,payload) values(%s,%s,%s,%s,%s)",
        (room, task, actor, kind, Jsonb(redaction.redact(payload))),
    )


def visible_version(db, room, file, version):
    return db.execute(
        """select f.name,octet_length(v.content) from files f join versions v using(room,id)
           where f.room=%s and f.id=%s and v.version=%s and not f.restricted""",
        (room, file, version),
    ).fetchone()


ACTIVE = (
    "ready",
    "running",
    "waiting_for_tool",
    "waiting_for_human",
    "verifying",
    "paused",
    "indeterminate",
)


def close_tool_requests(db, room, run):
    """Cancel requests that have not started when their run stops waiting."""
    db.execute(
        """update tool_executions set state='cancelled',finished=clock_timestamp()
        where room=%s and run=%s and state in ('awaiting_approval','queued')""",
        (room, run["id"]),
    )


def leave_waiting(db, room, run):
    """Close requests that a run no longer waits for."""
    db.execute(
        "update work_questions set superseded=true where room=%s and run=%s and answer is null",
        (room, run["id"]),
    )
    db.execute(
        """update agent_delegations set state='withdrawn' where room=%s and run=%s
        and state='pending' and wait""",
        (room, run["id"]),
    )


def artifacts(db, room, rid):
    """The files that a result consists of, each once in its latest version.

    An attempt that was lost or stopped may have returned files before it ended. They
    stay in the sandbox, and are part of a result only when a later attempt returns them.
    """
    return [
        {"file": file, "version": version, "name": name, "sha256": sha}
        for file, version, name, sha in db.execute(
            """select distinct on (f.name,a.file) a.file,a.version,f.name,a.sha
            from run_artifacts a join files f on f.room=a.room and f.id=a.file
            left join agent_run_steps s on s.room=a.room and s.run=a.run and s.step=a.attempt
            where a.room=%s and a.run=%s
              and (a.attempt is null or s.state in ('running','completed'))
            order by f.name,a.file,a.attempt desc nulls last,a.version desc""",
            (room, rid),
        )
    ]


def delivered(db, room, run):
    """Refuse to accept a result while its code has moved on."""
    named = run["checkpoint"]["submission"].get("workspace")
    row = (
        named
        and db.execute(
            "select head from workspaces where room=%s and id=%s and state='open'",
            (room, named["id"]),
        ).fetchone()
    )
    if row and row[0] != named["revision"]:
        raise HTTPException(
            409,
            f"The code is at revision {row[0]}, and this result is about revision "
            f"{named['revision']}. Ask the agent to submit again.",
        )


QUEUE_LIMIT = 100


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


def member_is_human(db, room, name):
    return db.execute(
        "select human from assignments where room=%s and name=%s", (room, name)
    ).fetchone()[0]


def people_only(db, room, actor):
    if not member_is_human(db, room, actor):
        raise HTTPException(403, "Workers read messages through their own inbox.")
