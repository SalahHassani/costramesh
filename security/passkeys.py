"""Sign in with a passkey (fingerprint, face or device PIN), and see and end sign-ins.

A passkey sign-in gives the browser a short session instead of the long member key. The
session ends after twelve hours without use, or at once when it is signed out. A member
who has a passkey is asked for it again before risky actions."""

import json
import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from core import hashing

SCHEMA = """
create table passkeys(
 id uuid primary key, room bigint not null references rooms on delete cascade, name text not null,
 credential bytea not null, public_key bytea not null, sign_count bigint not null default 0,
 label text not null, created timestamptz not null default now(), used timestamptz,
 unique(room,credential));
create index passkey_member on passkeys(room,name);
create table web_sessions(
 id uuid primary key, digest bytea unique not null,
 room bigint not null references rooms on delete cascade, name text not null,
 browser text not null default '', created timestamptz not null default now(),
 used timestamptz not null default now());
create table recovery_codes(
 room bigint not null references rooms on delete cascade, name text not null,
 digest bytea not null, primary key(room,name,digest));
create table passkey_challenges(
 room bigint not null references rooms on delete cascade, name text not null,
 purpose text not null, challenge bytea not null, expires timestamptz not null,
 primary key(room,name,purpose));
create table passkey_confirmed(
 room bigint not null references rooms on delete cascade, key_digest bytea not null,
 until timestamptz not null, primary key(room,key_digest));
"""
IDLE = "12 hours"
CONFIRM = "Confirm with your passkey."
CODES = 8


def session_valid(db, room, name, digest):
    """Whether this is a live passkey session of a person who is still a member."""
    return bool(
        db.execute(
            f"""select 1 from web_sessions s join member_keys k using(room,name)
            join assignments a using(room,name)
            where s.room=%s and s.name=%s and s.digest=%s and a.human and k.expires>now()
              and s.used>clock_timestamp()-interval '{IDLE}'""",
            (room, name, digest),
        ).fetchone()
    )


def touch(db, room, digest):
    db.execute(
        "update web_sessions set used=now() where room=%s and digest=%s", (room, digest)
    )


def forget(db, room, name):
    """A removed member keeps no way to sign in."""
    for table in ("passkeys", "web_sessions", "recovery_codes"):
        db.execute(f"delete from {table} where room=%s and name=%s", (room, name))


def has_passkey(db, room, name):
    return bool(
        db.execute(
            "select 1 from passkeys where room=%s and name=%s", (room, name)
        ).fetchone()
    )


def require(db, room, name, key_digest):
    """Before a risky action of a member who has a passkey."""
    if not has_passkey(db, room, name):
        return
    if not db.execute(
        "select 1 from passkey_confirmed where room=%s and key_digest=%s and until>now()",
        (room, key_digest),
    ).fetchone():
        raise HTTPException(403, CONFIRM)


def require_here(db, room, name, authorization):
    """The same for a route that only knows the session of the caller."""
    row = db.execute(
        "select key_digest from api_sessions where digest=%s",
        (hashing.digest(authorization),),
    ).fetchone()
    require(db, room, name, row and row[0] and bytes(row[0]))


class Credential(BaseModel):
    credential: dict
    label: str = Field(default="Passkey", max_length=60)


class Who(BaseModel):
    sandbox_id: str = Field(max_length=100)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")


class Login(Who):
    credential: dict


class Recover(Who):
    code: str = Field(min_length=8, max_length=40)


def origin(request):
    """The page that may use the passkey: the address the person opened."""
    host = request.url.hostname
    return host, request.headers.get(
        "origin"
    ) or f"{request.url.scheme}://{request.url.netloc}"


def remember(db, room, name, purpose, challenge):
    db.execute(
        """insert into passkey_challenges values(%s,%s,%s,%s,now()+interval '5 minutes')
        on conflict(room,name,purpose) do update
        set challenge=excluded.challenge,expires=excluded.expires""",
        (room, name, purpose, challenge),
    )


def take(db, room, name, purpose):
    """A challenge works once."""
    row = db.execute(
        """delete from passkey_challenges where room=%s and name=%s and purpose=%s
        returning challenge,expires>now()""",
        (room, name, purpose),
    ).fetchone()
    if not row or not row[1]:
        raise HTTPException(400, "Try again.")
    return bytes(row[0])


def descriptors(db, room, name):
    return [
        PublicKeyCredentialDescriptor(id=bytes(item))
        for (item,) in db.execute(
            "select credential from passkeys where room=%s and name=%s", (room, name)
        )
    ]


def check(db, room, name, purpose, credential, request):
    """Verify a signature of one of the member's passkeys."""
    rp, page = origin(request)
    challenge = take(db, room, name, purpose)
    try:
        raw = base64url_to_bytes(credential["rawId"])
        row = db.execute(
            "select id,public_key,sign_count from passkeys where room=%s and name=%s and credential=%s",
            (room, name, raw),
        ).fetchone()
        if not row:
            raise ValueError("unknown")
        done = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp,
            expected_origin=page,
            credential_public_key=bytes(row[1]),
            credential_current_sign_count=row[2],
            require_user_verification=True,
        )
    except Exception as error:
        raise HTTPException(401, "The passkey was not accepted.") from error
    db.execute(
        "update passkeys set sign_count=%s,used=now() where id=%s",
        (done.new_sign_count, row[0]),
    )


def start_session(db, room, name, browser):
    token = "cms_" + secrets.token_urlsafe(32)
    db.execute(
        f"delete from web_sessions where room=%s and used<now()-interval '{IDLE}'",
        (room,),
    )
    db.execute(
        "insert into web_sessions(id,digest,room,name,browser) values(%s,%s,%s,%s,%s)",
        (uuid4(), hashing.digest(token), room, name, browser[:120]),
    )
    return {"api_key": token}


def routes(access, session, store, audit):
    router = APIRouter(prefix="/passkeys")

    def member(authorization):
        found = session(authorization)
        if not found or not found.human or not found.key_digest:
            raise HTTPException(403, "Passkeys are for people in protected sandboxes.")
        return found

    def open_room(db, sandbox_id):
        row = db.execute(
            "select id from rooms where invite=%s and security='key' and expires>now() for update",
            (sandbox_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "No such protected sandbox.")
        return row[0]

    @router.post("/register/options")
    def register_options(request: Request, authorization: str = Header()):
        found = member(authorization)
        with access(authorization, "post") as (db, room, name):
            require(db, room, name, found.key_digest)
            options = generate_registration_options(
                rp_id=origin(request)[0],
                rp_name="CostraMesh",
                user_name=name,
                user_id=f"{room}:{name}".encode(),
                exclude_credentials=descriptors(db, room, name),
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.PREFERRED,
                    user_verification=UserVerificationRequirement.REQUIRED,
                ),
            )
            remember(db, room, name, "register", options.challenge)
            return json.loads(options_to_json(options))

    @router.post("/register/verify")
    def register_verify(
        body: Credential, request: Request, authorization: str = Header()
    ):
        member(authorization)
        rp, page = origin(request)
        with access(authorization, "post") as (db, room, name):
            challenge = take(db, room, name, "register")
            try:
                done = verify_registration_response(
                    credential=body.credential,
                    expected_challenge=challenge,
                    expected_rp_id=rp,
                    expected_origin=page,
                    require_user_verification=True,
                )
            except Exception as error:
                raise HTTPException(400, "The passkey could not be added.") from error
            first = not has_passkey(db, room, name)
            db.execute(
                """insert into passkeys(id,room,name,credential,public_key,sign_count,label)
                values(%s,%s,%s,%s,%s,%s,%s)""",
                (
                    uuid4(),
                    room,
                    name,
                    done.credential_id,
                    done.credential_public_key,
                    done.sign_count,
                    body.label,
                ),
            )
            audit.write(db, room, name, "passkey.added")
            codes = []
            if first:
                # Long enough that the digest in a leaked backup does not give the code away.
                codes = [secrets.token_hex(10) for _ in range(CODES)]
                db.execute(
                    "delete from recovery_codes where room=%s and name=%s", (room, name)
                )
                for code in codes:
                    db.execute(
                        "insert into recovery_codes values(%s,%s,%s)",
                        (room, name, hashing.digest(code)),
                    )
            return {"recovery_codes": codes}

    @router.post("/login/options")
    def login_options(body: Who, request: Request):
        with store.connect() as db:
            room = open_room(db, body.sandbox_id)
            known = descriptors(db, room, body.name)
            if not known:
                raise HTTPException(404, "No passkey for this name. Use your key.")
            options = generate_authentication_options(
                rp_id=origin(request)[0],
                allow_credentials=known,
                user_verification=UserVerificationRequirement.REQUIRED,
            )
            remember(db, room, body.name, "login", options.challenge)
            return json.loads(options_to_json(options))

    @router.post("/login/verify")
    def login_verify(body: Login, request: Request):
        with store.connect() as db:
            room = open_room(db, body.sandbox_id)
            check(db, room, body.name, "login", body.credential, request)
            audit.write(db, room, body.name, "passkey.signin")
            return start_session(
                db, room, body.name, request.headers.get("user-agent", "")
            )

    @router.post("/recover")
    def recover(body: Recover, request: Request):
        """One printed code signs in once, when every device with a passkey is lost."""
        with store.connect() as db:
            room = open_room(db, body.sandbox_id)
            used = db.execute(
                "delete from recovery_codes where room=%s and name=%s and digest=%s returning 1",
                (room, body.name, hashing.digest(body.code.strip().lower())),
            ).fetchone()
            if not used:
                raise HTTPException(401, "That code is not valid.")
            audit.write(db, room, body.name, "passkey.recovery")
            started = start_session(
                db, room, body.name, request.headers.get("user-agent", "")
            )
            # The lost device may not add or confirm anything, so this session may.
            db.execute(
                """insert into passkey_confirmed values(%s,%s,now()+interval '10 minutes')
                on conflict(room,key_digest) do update set until=excluded.until""",
                (room, hashing.digest(started["api_key"])),
            )
            return started

    @router.post("/confirm/options")
    def confirm_options(request: Request, authorization: str = Header()):
        member(authorization)
        with access(authorization, "read") as (db, room, name):
            known = descriptors(db, room, name)
        options = generate_authentication_options(
            rp_id=origin(request)[0],
            allow_credentials=known,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        with access(authorization, "post") as (db, room, name):
            remember(db, room, name, "confirm", options.challenge)
        return json.loads(options_to_json(options))

    @router.post("/confirm/verify")
    def confirm_verify(
        body: Credential, request: Request, authorization: str = Header()
    ):
        found = member(authorization)
        with access(authorization, "post") as (db, room, name):
            check(db, room, name, "confirm", body.credential, request)
            db.execute(
                """insert into passkey_confirmed values(%s,%s,now()+interval '5 minutes')
                on conflict(room,key_digest) do update set until=excluded.until""",
                (room, found.key_digest),
            )
        return {"confirmed": True}

    @router.get("/devices")
    def devices(authorization: str = Header()):
        found = member(authorization)
        with access(authorization, "read") as (db, room, name):
            return {
                "passkeys": [
                    {"id": i, "label": label, "used": used}
                    for i, label, used in db.execute(
                        "select id,label,used from passkeys where room=%s and name=%s order by created",
                        (room, name),
                    )
                ],
                "sessions": [
                    {
                        "id": i,
                        "browser": browser,
                        "used": used,
                        "this": digest == found.key_digest,
                    }
                    for i, browser, used, digest in db.execute(
                        f"""select id,browser,used,digest from web_sessions
                        where room=%s and name=%s and used>now()-interval '{IDLE}' order by used desc""",
                        (room, name),
                    )
                ],
            }

    @router.delete("/sessions/{sid}")
    def sign_out(sid: UUID, authorization: str = Header()):
        member(authorization)
        with access(authorization, "post") as (db, room, name):
            if not db.execute(
                "delete from web_sessions where room=%s and name=%s and id=%s returning 1",
                (room, name, sid),
            ).fetchone():
                raise HTTPException(404)
            audit.write(db, room, name, "passkey.signout")
        return {"signed_out": True}

    @router.delete("/{pid}")
    def remove(pid: UUID, authorization: str = Header()):
        found = member(authorization)
        with access(authorization, "post") as (db, room, name):
            require(db, room, name, found.key_digest)
            if not db.execute(
                "delete from passkeys where room=%s and name=%s and id=%s returning 1",
                (room, name, pid),
            ).fetchone():
                raise HTTPException(404)
            audit.write(db, room, name, "passkey.removed")
        return {"removed": True}

    return router
