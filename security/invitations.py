"""One-time, room-bound invitations. Keep verification and consumption atomic."""

import secrets

import jwt
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr

from security import access_control as acl
from security import passkeys, plugins

SCHEMA = """
create table if not exists invitations(
 room bigint references rooms on delete cascade, name text,
 signing_key bytea not null, expires timestamptz not null, primary key(room,name));
"""


class Redemption(BaseModel):
    sandbox_id: str = Field(max_length=100)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    human: bool = False
    invitation: SecretStr = Field(max_length=2048)


def routes(access, store, auth, policy, audit):
    router = APIRouter()

    @router.post("/invitations")
    def invite(
        member: acl.Member,
        response: Response,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        with access(authorization, "key.issue") as (db, room, actor):
            plugins.owner(db, room, x_owner)
            passkeys.require_here(db, room, actor, authorization)
            if not db.execute(
                "select 1 from rooms where id=%s and security='key'", (room,)
            ).fetchone():
                raise HTTPException(403)
            if db.execute(
                "select 1 from assignments where room=%s and name=%s",
                (room, member.name),
            ).fetchone():
                raise HTTPException(
                    409,
                    "Name already assigned. Use Issue key for an existing participant.",
                )
            secret = secrets.token_bytes(32)
            expiry = db.execute(
                """insert into invitations(room,name,signing_key,expires)
    select id,%s,%s,least(expires,now()+%s*interval '1 hour') from rooms where id=%s
    on conflict(room,name) do update set signing_key=excluded.signing_key,expires=excluded.expires returning expires""",
                (member.name, secret, member.hours, room),
            ).fetchone()[0]
            token = jwt.encode(
                {
                    "aud": str(room),
                    "sub": member.name,
                    "role": member.role,
                    "human": member.human,
                    "exp": expiry,
                },
                secret,
                algorithm="HS256",
            )
            audit.write(db, room, actor, "invited " + member.name)
            response.headers["Cache-Control"] = "no-store"
            return {"invitation": token, "expires": expiry, "name": member.name}

    @router.post("/invitations/redeem")
    def redeem(body: Redemption, response: Response):
        invalid = HTTPException(
            403, "Invitation unavailable. Check the ID, name and invitation."
        )
        if not auth.accept(body):
            raise invalid
        with store.connect() as db:
            row = db.execute(
                """select r.id,i.signing_key,i.expires from rooms r join invitations i on i.room=r.id
   where r.invite=%s and r.security='key' and r.expires>now() and i.name=%s and i.expires>now() for update of r,i""",
                (body.sandbox_id, body.name),
            ).fetchone()
            if not row:
                raise invalid
            room, secret, expiry = row
            try:
                claims = jwt.decode(
                    body.invitation.get_secret_value(),
                    secret,
                    algorithms=["HS256"],
                    audience=str(room),
                    subject=body.name,
                    options={"require": ["exp", "sub", "aud", "role", "human"]},
                )
            except jwt.InvalidTokenError as exc:
                raise invalid from exc
            if claims["human"] is not body.human or not policy.check(
                body.name, "invite.redeem", room
            ):
                raise invalid
            acl.act(db, body.name)
            member = acl.Member(
                name=body.name, role=claims["role"], human=body.human, hours=168
            )
            result = acl.issue(db, room, member)
            db.execute(
                "update member_keys set expires=%s where room=%s and name=%s",
                (expiry, room, body.name),
            )
            audit.write(db, room, body.name, "invite.redeem")
            response.headers["Cache-Control"] = "no-store"
            return {**result, "expires": expiry, "role": member.role}

    return router
