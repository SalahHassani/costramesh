"""Add an agent with one line: a one-time code instead of a key to paste.

The page asks for a code, the person runs one command, and that program swaps the code for
the real keys, which never appear on screen or in the terminal history."""

import secrets
import shlex
import sys
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from agents import chat_turns
from security import access_control as acl
from security import passkeys, plugins

SCHEMA = """
create table connect_codes(
 id uuid primary key, room bigint not null references rooms on delete cascade,
 digest bytea not null unique, name text not null, about text not null,
 tool text not null, can text not null, issuer text not null,
 expires timestamptz not null, used timestamptz,
 step text not null default 'waiting', problem text not null default '');
"""
MINUTES = 10
STEPS = ("waiting", "code used", "tool found", "signed in", "connected")


class Wanted(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    tool: Literal["claude-code", "codex"]
    can: Literal["chat", "tasks", "both"] = "chat"
    about: str = Field(default="", max_length=300)
    # Where it works. The person writes the folder or address into the line themselves,
    # so the server never learns it.
    work: Literal["none", "git", "folder"] = "none"


class Code(BaseModel):
    code: str = Field(min_length=10, max_length=80)


class Progress(Code):
    step: Literal["tool found", "signed in", "connected"] | None = None
    problem: str = Field(default="", max_length=300)


def command(url, code):
    """A line that also works outside the virtual environment."""
    if Path("/.dockerenv").exists():
        # The server's own paths mean nothing on the person's computer.
        return " ".join(("./costra", "join", shlex.quote(url), shlex.quote(code)))
    script = Path(__file__).parents[1] / "join.py"
    return " ".join(
        shlex.quote(part) for part in (sys.executable, str(script), url, code)
    )


def packaged(url, code):
    """The same line for a computer that has only the costramesh-agent package."""
    return " ".join(("costramesh-agent", shlex.quote(url), shlex.quote(code)))


def redeem(db, code):
    row = db.execute(
        """select id,room,name,about,tool,can,issuer from connect_codes
        where digest=%s and used is null and expires>now() for update""",
        (acl.digest(code),),
    ).fetchone()
    if not row:
        raise HTTPException(
            404, "This code was used or has expired. Get a new command."
        )
    cid, room, name, about, tool, can, issuer = row
    invite, security, persistent = db.execute(
        """select invite,security,expires='infinity' from rooms
        where id=%s and expires>now() for update""",
        (room,),
    ).fetchone() or (None, None, None)
    if not invite:
        raise HTTPException(404, "The sandbox is closed.")
    found = {
        "sandbox_id": invite,
        "name": name,
        "tool": tool,
        "can": can,
        "about": about,
    }
    acl.act(db, issuer)
    if security == "key":
        if can != "tasks":
            found["api_key"] = acl.issue(
                db,
                room,
                acl.Member(name=name, hours=168),
                permanent=persistent,
            )["api_key"]
        if can != "chat":
            found["worker_token"] = worker_key(db, room, name, tool, about, issuer)
    db.execute(
        "update connect_codes set used=now(),step='code used' where id=%s", (cid,)
    )
    return found


def worker_key(db, room, name, tool, about, issuer):
    """The task side of the agent: its profile in the office and a key for its worker."""
    from agents.agent_registry import Profile, config_payload
    from agents.gateway import NewCredential, new_credential

    row = db.execute(
        "select id,config->>'provider' from agents where room=%s and owner=%s and name=%s",
        (room, issuer, name),
    ).fetchone()
    if row and row[1] != "external":
        raise HTTPException(409, "You already have another agent with that name.")
    aid = row[0] if row else uuid4()
    if not row:
        profile = Profile(
            name=name,
            provider="external",
            tool=tool,
            description=about,
            shared=True,
            permissions={"task.execute"},
        )
        (share,) = db.execute(
            "select share_learning from rooms where id=%s", (room,)
        ).fetchone()
        if share:
            # The person ticked that agents of this sandbox share what they learn.
            profile.permissions |= {"memory.recall", "memory.keep"}
        db.execute(
            "insert into agents(room,id,owner,name,shared,config) values(%s,%s,%s,%s,true,%s)",
            (room, aid, issuer, name, config_payload(profile)),
        )
    return new_credential(db, room, aid, issuer, NewCredential(label="One command"))[
        "token"
    ]


def routes(access, session, store):
    router = APIRouter(prefix="/connect")

    @router.post("", status_code=201)
    def create(
        wanted: Wanted,
        request: Request,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        found = session(authorization)
        if not found or not found.human:
            raise HTTPException(403, "A person has to add an agent.")
        with access(authorization, "read") as (db, room, _name):
            protected = db.execute(
                "select security='key' from rooms where id=%s", (room,)
            ).fetchone()[0]
        with access(authorization, "key.issue" if protected else "post") as (
            db,
            room,
            actor,
        ):
            if protected:
                plugins.owner(db, room, x_owner)
                passkeys.require(db, room, actor, found.key_digest)
            elif wanted.can != "chat":
                raise HTTPException(409, "Tasks need a protected sandbox.")
            if db.execute(
                "select 1 from assignments where room=%s and name=%s and human",
                (room, wanted.name),
            ).fetchone():
                raise HTTPException(409, "A person uses that name. Choose another one.")
            code, cid = "cmc_" + secrets.token_urlsafe(18), uuid4()
            db.execute(
                "delete from connect_codes where room=%s and expires<now()-interval '1 day'",
                (room,),
            )
            db.execute(
                """insert into connect_codes(id,room,digest,name,about,tool,can,issuer,expires)
                values(%s,%s,%s,%s,%s,%s,%s,%s,now()+%s*interval '1 minute')""",
                (
                    cid,
                    room,
                    acl.digest(code),
                    wanted.name,
                    wanted.about,
                    wanted.tool,
                    wanted.can,
                    actor,
                    MINUTES,
                ),
            )
        url = str(request.base_url).rstrip("/")
        where = {
            "git": " --repo YOUR_REPOSITORY",
            "folder": " --folder YOUR_FOLDER",
        }.get(wanted.work if wanted.can != "chat" else "none", "")
        return {
            "id": cid,
            "command": command(url, code) + where,
            "again": command(url, wanted.name),
            "packaged": packaged(url, code) + where,
            "minutes": MINUTES,
        }

    @router.get("/{cid}")
    def progress(cid: str, authorization: str = Header()):
        with access(authorization, "read") as (db, room, _name):
            row = db.execute(
                """select step,problem,used is null and expires<now(),name
                from connect_codes where room=%s and id::text=%s""",
                (room, cid),
            ).fetchone()
            if not row:
                raise HTTPException(404)
            step, problem, expired, name = row
            # A live chat agent proves the last step by itself.
            if name in chat_turns.online(db, room):
                step = "connected"
        return {"step": step, "steps": STEPS, "problem": problem, "expired": expired}

    @router.post("/redeem")
    def swap(body: Code):
        with store.connect() as db:
            return redeem(db, body.code)

    @router.post("/progress")
    def report(body: Progress):
        """The connecting program says how far it came, for an hour after its code."""
        with store.connect() as db:
            done = db.execute(
                """update connect_codes set step=coalesce(%s,step),problem=%s
                where digest=%s and used>now()-interval '1 hour' returning 1""",
                (body.step, body.problem, acl.digest(body.code)),
            ).fetchone()
        if not done:
            raise HTTPException(404)
        return {"noted": True}

    return router
