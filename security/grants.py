"""Approval state for restricted files. All callers hold the room lock."""

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

SCHEMA = """
update assignments a set powers=array_append(a.powers,'grant.request')
 from rooms r where a.room=r.id and r.security='key' and not ('grant.request'=any(a.powers));
update assignments a set powers=array_append(a.powers,'grant.review')
 from rooms r where a.room=r.id and r.security='key' and a.role='coordinator' and not ('grant.review'=any(a.powers));
alter table files add column if not exists restricted boolean not null default false;
create table if not exists file_requests(
 id text primary key, room bigint, fid text, applicant text, permission text, reason text,
 state text default 'pending', reviewer text, created timestamptz default now(),
 expires timestamptz default now()+interval '1 hour',
 foreign key(room,fid) references files on delete cascade,
 foreign key(room,applicant) references member_keys on delete cascade);
create index if not exists file_request_lookup on file_requests(room,applicant,fid);
create or replace view live_grants as
 select room,applicant,fid,permission from file_requests where state='approved' and expires>now();
"""


class Application(BaseModel):
    permission: Literal["read", "write"]
    reason: str = Field(max_length=400, pattern=r"\S")


class Decision(BaseModel):
    action: Literal["approve", "decline", "revoke"]


def reviewer(db, room, name):
    return bool(
        db.execute(
            """select 1 from assignments a join rooms r on r.id=a.room
 where a.room=%s and a.name=%s and a.human and a.role='coordinator' and r.security='key'""",
            (room, name),
        ).fetchone()
    )


def rights(db, room, name):
    rows = db.execute(
        """select f.id,f.restricted,v.author,
 exists(select 1 from live_grants g where g.room=f.room and g.fid=f.id and g.applicant=%s),
 exists(select 1 from live_grants g where g.room=f.room and g.fid=f.id and g.applicant=%s and g.permission='write')
 from files f join versions v using(room,id) where f.room=%s and v.version=1""",
        (name, name, room),
    )
    return {
        fid: {
            "restricted": restricted,
            "readable": not restricted or author == name or read,
            "writable": not restricted or author == name or write,
        }
        for fid, restricted, author, read, write in rows
    }


def queue(db, room, name):
    review = reviewer(db, room, name)
    rows = db.execute(
        """select q.id,f.name,q.applicant,q.permission,q.reason,
 case when q.expires<=now() and q.state in ('pending','approved') then 'expired' else q.state end,
 q.reviewer,q.expires,q.fid from file_requests q join files f on f.room=q.room and f.id=q.fid
 where q.room=%s and (q.applicant=%s or %s)
 order by q.created desc""",
        (room, name, review),
    )
    return [
        {
            "id": i,
            "file": filename,
            "applicant": a,
            "permission": p,
            "reason": why,
            "state": state,
            "reviewer": by,
            "expires": expiry,
            "file_id": fid,
            "can_review": review and a != name,
        }
        for i, filename, a, p, why, state, by, expiry, fid in rows
    ]


def routes(access):
    router = APIRouter()

    @router.post("/files/{fid}/requests")
    def request_access(fid: str, body: Application, authorization: str = Header()):
        with access(authorization, "grant.request") as (db, room, actor):
            item = rights(db, room, actor).get(fid)
            if not item or not item["restricted"]:
                raise HTTPException(404)
            if item["readable" if body.permission == "read" else "writable"]:
                raise HTTPException(409, "Permission already granted.")
            if (
                body.permission == "write"
                and not db.execute(
                    "select 1 from assignments where room=%s and name=%s and role<>'observer'",
                    (room, actor),
                ).fetchone()
            ):
                raise HTTPException(403, "Observers cannot request write access.")
            if db.execute(
                """select 1 from file_requests where room=%s and fid=%s and applicant=%s and state='pending' and expires>now()""",
                (room, fid, actor),
            ).fetchone():
                raise HTTPException(409, "A request is already pending.")
            rid = uuid4().hex
            db.execute(
                "insert into file_requests(id,room,fid,applicant,permission,reason) values(%s,%s,%s,%s,%s,%s)",
                (rid, room, fid, actor, body.permission, body.reason),
            )
            return {"id": rid, "state": "pending"}

    @router.post("/approvals/{rid}")
    def decide(rid: str, body: Decision, authorization: str = Header()):
        with access(authorization, "grant.review") as (db, room, actor):
            if not reviewer(db, room, actor):
                raise HTTPException(403)
            row = db.execute(
                """select q.applicant,q.state from file_requests q join member_keys k on k.room=q.room and k.name=q.applicant
   where q.room=%s and q.id=%s and q.expires>now() and k.expires>now()""",
                (room, rid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Request expired or unavailable.")
            if row[0] == actor:
                raise HTTPException(
                    403, "Another coordinator must review this request."
                )
            if row[1] != ("approved" if body.action == "revoke" else "pending"):
                raise HTTPException(409, "Already reviewed.")
            state = {"approve": "approved", "decline": "declined", "revoke": "revoked"}[
                body.action
            ]
            db.execute(
                """update file_requests set state=%s,reviewer=%s,
   expires=case when %s='approved' then least(now()+interval '24 hours',k.expires) else file_requests.expires end
   from member_keys k where file_requests.id=%s and k.room=file_requests.room and k.name=file_requests.applicant""",
                (state, actor, state, rid),
            )
            db.execute(
                "insert into audit(room,actor,action) values(%s,%s,%s)",
                (room, actor, f"file.{state} {rid}"),
            )
            return {"state": state}

    return router
