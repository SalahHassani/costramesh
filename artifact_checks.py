"""Human-authorized verification of immutable shared artifacts."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import execution_profiles
import planning
from access_control import protected

SCHEMA = """
create table artifact_checks(
 room bigint not null, id uuid not null, task text not null, file text not null, version int not null,
 profile text not null, actor text not null, nonce text not null, actor_digest bytea not null,
 state text not null check(state in ('queued','running','passed','failed','cancelled')),
 fence uuid, deadline timestamptz, result jsonb, created timestamptz not null default clock_timestamp(),
 primary key(room,id), unique(room,actor,nonce),
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,file,version) references versions(room,id,version) on delete cascade,
 foreign key(room,actor) references assignments(room,name));
create index artifact_check_due on artifact_checks(state,deadline,created);
"""


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=100)
    task: planning.TaskKey
    file: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)
    profile: execution_profiles.ProfileName


@dataclass(frozen=True)
class Job:
    room: int
    identifier: UUID
    fence: UUID
    profile: execution_profiles.ProfileName
    content: bytes


def visible_version(db, room, file, version):
    return db.execute(
        """select f.name,octet_length(v.content) from files f join versions v using(room,id)
           where f.room=%s and f.id=%s and v.version=%s and not f.restricted""",
        (room, file, version),
    ).fetchone()


def prerequisites(db, room, task, requirements):
    checks = []
    for need in requirements:
        row = db.execute(
            """select id from artifact_checks where room=%s and task=%s and file=%s
               and version=%s and profile=%s and state='passed'
               order by created desc,id limit 1""",
            (room, task, need["file"], need["version"], need["profile"]),
        ).fetchone()
        if not row:
            raise HTTPException(
                409, f"The task still needs a passed {need['profile']} artifact check."
            )
        checks.append(str(row[0]))
    return checks


def auth_tuple(db, room, actor):
    return db.execute(
        """select a.name,a.powers,a.role,r.security,k.digest
        from rooms r join assignments a on a.room=r.id and a.human
        join member_keys k on k.room=a.room and k.name=a.name
        where r.id=%s and r.security='key' and r.expires>now() and k.expires>now() and a.name=%s""",
        (room, actor),
    ).fetchone()


def authorized(policy, room, auth, digest=None):
    return (
        auth
        and (digest is None or auth[4] == digest)
        and policy.check(auth[:4], "mission.manage", room)
        and policy.check(auth[:4], "tool.invoke", room)
    )


def as_dict(row):
    rid, task, file, version, profile, actor, state, result, created = row
    return {
        "id": rid,
        "task": task,
        "file": file,
        "version": version,
        "profile": profile,
        "actor": actor,
        "state": state,
        "result": result,
        "created": created,
    }


def enqueue(db, room, actor, body, policy):
    previous = db.execute(
        """select id,task,file,version,profile,actor,state,result,created
        from artifact_checks where room=%s and actor=%s and nonce=%s""",
        (room, actor, body.key),
    ).fetchone()
    if previous:
        if previous[1:5] != (body.task, body.file, body.version, body.profile):
            raise HTTPException(409, "That check key was used for different inputs.")
        return as_dict(previous)
    auth = auth_tuple(db, room, actor)
    if not authorized(policy, room, auth):
        raise HTTPException(403, "Artifact verification requires tool permission.")
    item = planning.task_rows(db, room)
    if not any(row["key"] == body.task for row in item):
        raise HTTPException(404, "Mission task unavailable.")
    source = visible_version(db, room, body.file, body.version)
    if not source:
        raise HTTPException(404, "Shared artifact version unavailable.")
    profile = execution_profiles.PROFILES[body.profile]
    if (
        not source[0].lower().endswith(profile.suffix)
        or source[1] > execution_profiles.MAX_INPUT
    ):
        raise HTTPException(
            422, "The file type or size is incompatible with the selected check."
        )
    if profile.command:
        execution_profiles.check_environment(profile)
    if (
        db.execute(
            "select count(*) from artifact_checks where room=%s and state in ('queued','running')",
            (room,),
        ).fetchone()[0]
        >= 12
    ):
        raise HTTPException(
            409, "The workspace already has twelve pending artifact checks."
        )
    rid = uuid4()
    record = db.execute(
        """insert into artifact_checks(room,id,task,file,version,profile,actor,nonce,actor_digest,state)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued')
        returning id,task,file,version,profile,actor,state,result,created""",
        (
            room,
            rid,
            body.task,
            body.file,
            body.version,
            body.profile,
            actor,
            body.key,
            auth[4],
        ),
    ).fetchone()
    planning.event(
        db,
        room,
        body.task,
        actor,
        "artifact.check.queued",
        check=str(rid),
        profile=body.profile,
    )
    return as_dict(record)


def finish_record(db, room, rid, task, actor, state, result):
    file, version, profile = db.execute(
        """update artifact_checks set state=%s,result=%s,fence=null,deadline=null
        where room=%s and id=%s returning file,version,profile""",
        (state, Jsonb(result), room, rid),
    ).fetchone()
    planning.event(
        db,
        room,
        task,
        actor,
        "artifact.check." + state,
        check=str(rid),
        file=file,
        version=version,
        profile=profile,
    )


def claim(store, policy):
    with store.connect() as db:
        candidate = db.execute(
            """select r.id,c.id from artifact_checks c join rooms r on r.id=c.room
            where c.state='queued' or (c.state='running' and c.deadline<=clock_timestamp())
            order by c.created,c.id limit 1 for update of r skip locked"""
        ).fetchone()
        if not candidate:
            return False
        room, rid = candidate
        row = db.execute(
            """select task,file,version,profile,actor,actor_digest,state from artifact_checks
            where room=%s and id=%s and (state='queued' or (state='running' and deadline<=clock_timestamp()))""",
            (room, rid),
        ).fetchone()
        if not row:
            return False
        task, file, version, profile, actor, digest, state = row
        auth = auth_tuple(db, room, actor)
        if (
            not authorized(policy, room, auth, digest)
            or not visible_version(db, room, file, version)
            or state == "running"
        ):
            finish_record(
                db,
                room,
                rid,
                task,
                actor,
                "cancelled",
                {
                    "diagnostic": "Check interrupted or no longer authorized. Review before submitting again.",
                },
            )
            return True
        content = db.execute(
            "select content from versions where room=%s and id=%s and version=%s",
            (room, file, version),
        ).fetchone()[0]
        fence = uuid4()
        db.execute(
            """update artifact_checks set state='running',fence=%s,deadline=clock_timestamp()+interval '60 seconds'
            where room=%s and id=%s""",
            (fence, room, rid),
        )
        planning.event(db, room, task, actor, "artifact.check.running", check=str(rid))
        return Job(room, rid, fence, profile, content)


def dispatch(store, policy):
    job = claim(store, policy)
    if not isinstance(job, Job):
        return bool(job)
    try:
        result = execution_profiles.check(job.profile, job.content, job.identifier)
    except HTTPException as error:
        result = {"passed": False, "diagnostic": str(error.detail)}
    except Exception:  # noqa: BLE001 - untrusted input must end with a receipt.
        result = {"passed": False, "diagnostic": "The check stopped unexpectedly."}
    with store.connect() as db:
        if not db.execute(
            "select 1 from rooms where id=%s for update", (job.room,)
        ).fetchone():
            return True
        identity = db.execute(
            """select task,actor,actor_digest,file,version from artifact_checks
            where room=%s and id=%s and state='running' and fence=%s and deadline>clock_timestamp()""",
            (job.room, job.identifier, job.fence),
        ).fetchone()
        if not identity:
            return True
        task, actor, digest, file, version = identity
        auth = auth_tuple(db, job.room, actor)
        if not authorized(policy, job.room, auth, digest) or not visible_version(
            db, job.room, file, version
        ):
            finish_record(
                db,
                job.room,
                job.identifier,
                task,
                actor,
                "cancelled",
                {"diagnostic": "Authorization changed during the check."},
            )
        else:
            finish_record(
                db,
                job.room,
                job.identifier,
                task,
                actor,
                "passed" if result["passed"] else "failed",
                result,
            )
    return True


def routes(access, policy):
    router = APIRouter(prefix="/runtime")

    @router.get("/execution-profiles")
    def profiles(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return execution_profiles.discover()

    @router.get("/checks")
    def checks(
        authorization: str = Header(), limit: int = Query(default=30, ge=1, le=100)
    ):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return [
                as_dict(row)
                for row in db.execute(
                    """select id,task,file,version,profile,actor,state,result,created
                from artifact_checks where room=%s order by created desc,id limit %s""",
                    (room, limit),
                )
            ]

    @router.post("/checks", status_code=202)
    def queue(body: Request, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return enqueue(db, room, actor, body, policy)

    return router
