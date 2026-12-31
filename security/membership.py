"""Approval-based enrollment for persistent protected sandboxes."""

import secrets
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr

from security import access_control as acl
from security import passkeys, plugins

SCHEMA = """
create table sandbox_invites(
 room bigint primary key references rooms on delete cascade,
 digest bytea not null unique);
create table membership_requests(
 room bigint not null references rooms on delete cascade,
 id uuid not null unique,
 name text not null,
 digest bytea not null,
 state text not null default 'requested' check(state in ('requested','approved','rejected')),
 created timestamptz not null default now(),
 expires timestamptz not null default now()+interval '24 hours',
 reviewer text,
 primary key(room,id));
"""


class Application(BaseModel):
    code: SecretStr = Field(min_length=1, max_length=80)
    name: str = acl.Name


class Receipt(BaseModel):
    api_key: SecretStr = Field(min_length=1, max_length=128)


class Decision(BaseModel):
    action: Literal["approve", "reject"]
    role: Literal["worker", "observer"] = "worker"


def reset_invitation(db, room):
    db.execute("delete from sandbox_invites where room=%s", (room,))
    db.execute(
        """update membership_requests set state='rejected'
        where room=%s and state='requested'""",
        (room,),
    )


def create_invitation(db, room):
    reset_invitation(db, room)
    code = "cmi_" + secrets.token_urlsafe(24)
    db.execute(
        "insert into sandbox_invites(room,digest) values(%s,%s)",
        (room, acl.digest(code)),
    )
    return code


def routes(access, store, auth, policy, audit):
    router = APIRouter(prefix="/membership")

    @router.post("/invitation")
    def invite(
        response: Response, authorization: str = Header(), x_owner: str = Header()
    ):
        with access(authorization, "membership.review") as (db, room, actor):
            plugins.owner(db, room, x_owner)
            passkeys.require_here(db, room, actor, authorization)
            if not db.execute(
                "select 1 from rooms where id=%s and security='key' and expires='infinity'",
                (room,),
            ).fetchone():
                raise HTTPException(404)
            response.headers["Cache-Control"] = "no-store"
            return {"invitation_code": create_invitation(db, room)}

    @router.post("/requests", status_code=201)
    def apply(body: Application, response: Response):
        invalid = HTTPException(404, "Invitation unavailable.")
        if not auth.accept(body):
            raise invalid
        digest = acl.digest(body.code.get_secret_value())
        with store.connect() as db:
            row = db.execute(
                """select r.id from rooms r join sandbox_invites i on i.room=r.id
                where i.digest=%s and r.security='key' and r.expires='infinity'
                for update of r""",
                (digest,),
            ).fetchone()
            if not row or not policy.check(body.name, "membership.request", row[0]):
                raise invalid
            room = row[0]
            # Rotation may have taken the room lock while the application was waiting.
            if not db.execute(
                "select 1 from sandbox_invites where room=%s and digest=%s",
                (room, digest),
            ).fetchone():
                raise invalid
            pending = db.execute(
                """select count(*) from membership_requests
                where room=%s and state='requested' and expires>now()""",
                (room,),
            ).fetchone()[0]
            if pending >= 100:
                raise HTTPException(
                    429, "Ask the sandbox owner to clear pending requests."
                )
            request_id = uuid4()
            staged_key = "cm_" + secrets.token_urlsafe(32)
            db.execute(
                "insert into membership_requests(room,id,name,digest) values(%s,%s,%s,%s)",
                (room, request_id, body.name, acl.digest(staged_key)),
            )
            audit.write(db, room, body.name, "membership.request")
            response.headers["Cache-Control"] = "no-store"
            return {"id": request_id, "api_key": staged_key, "state": "requested"}

    @router.post("/requests/{request_id}/status")
    def status(request_id: UUID, body: Receipt, response: Response):
        invalid = HTTPException(404, "Request unavailable.")
        if not auth.accept(body):
            raise invalid
        with store.read_transaction() as db:
            row = db.execute(
                """select r.id,r.invite,q.name,case
                    when q.state='requested' and q.expires<=now() then 'expired'
                    when q.state='approved' and k.digest is null then 'revoked'
                    else q.state end
                from membership_requests q join rooms r on r.id=q.room
                left join member_keys k on k.room=q.room and k.name=q.name
                    and k.digest=q.digest and k.expires>now()
                where q.id=%s and q.digest=%s and r.expires>now()""",
                (request_id, acl.digest(body.api_key.get_secret_value())),
            ).fetchone()
            if not row or not policy.check(row[2], "membership.status", row[0]):
                raise invalid
            response.headers["Cache-Control"] = "no-store"
            result = {"state": row[3]}
            if row[3] == "approved":
                result["sandbox_id"] = row[1]
            return result

    @router.get("/requests")
    def pending(response: Response, authorization: str = Header()):
        with access(authorization, "membership.read") as (db, room, _):
            rows = db.execute(
                """select id,name,created from membership_requests
                where room=%s and state='requested' and expires>now()
                order by created,id""",
                (room,),
            )
            response.headers["Cache-Control"] = "no-store"
            return [
                {"id": rid, "name": name, "created": time} for rid, name, time in rows
            ]

    @router.post("/requests/{request_id}")
    def decide(request_id: UUID, body: Decision, authorization: str = Header()):
        with access(authorization, "membership.review") as (db, room, actor):
            row = db.execute(
                """select name,digest,state,expires>now() from membership_requests
                where room=%s and id=%s""",
                (room, request_id),
            ).fetchone()
            if not row:
                raise HTTPException(404)
            name, digest, state, active = row
            if state != "requested" or not active:
                raise HTTPException(409, "This request can no longer be reviewed.")
            state = "approved" if body.action == "approve" else "rejected"
            if body.action == "approve":
                passkeys.require_here(db, room, actor, authorization)
                if db.execute(
                    "select 1 from assignments where room=%s and name=%s", (room, name)
                ).fetchone():
                    raise HTTPException(409, "That name is already assigned.")
                acl.issue(
                    db,
                    room,
                    acl.Member(name=name, role=body.role, human=True),
                    permanent=True,
                    key_digest=digest,
                )
            db.execute(
                "update membership_requests set state=%s,reviewer=%s where room=%s and id=%s",
                (state, actor, room, request_id),
            )
            audit.write(db, room, actor, "membership." + state + " " + name)
            return {"state": state}

    return router
