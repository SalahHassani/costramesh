"""Stop a key before it is stored, and help to remove one that already is.

Keys of CostraMesh itself are always refused. Other forms can be sent anyway, because
the check can be wrong. Nothing here ever logs or returns the text that it refused."""

import re

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from core import hooks, redaction
from security import access_control as acl
from security import passkeys

OURS = re.compile(r"(?<![A-Za-z0-9])(?:cm|cmw|cmi|cmc|cms)_[A-Za-z0-9_-]{20,}")
# An owner token has no prefix, so it is compared with the one of this sandbox.
BARE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])")
WARNING = {
    "own": "This looks like a CostraMesh key. It was not sent. Remove it, and replace the key if you shared it anywhere else.",
    "other": "This looks like a password or key. It was not sent.",
}


def find(db, room, text):
    """'own' for a key of CostraMesh, 'other' for another secret, or nothing."""
    if OURS.search(text):
        return "own"
    bare = {acl.owner_digest(token) for token in BARE.findall(text)}
    if (
        bare
        and db.execute(
            "select 1 from rooms where id=%s and owner=any(%s)", (room, list(bare))
        ).fetchone()
    ):
        return "own"
    return "other" if redaction.suspicious(text) else None


def refused(db, room, text, allow=False):
    """What to tell the sender, or nothing when the text may be stored."""
    kind = find(db, room, text)
    if not kind or kind == "other" and allow:
        return None
    return kind


def record(db, room, actor, action):
    db.execute(
        "insert into audit(room,actor,action) values(%s,%s,%s)", (room, actor, action)
    )


def guard(db, room, text, allow=False):
    kind = refused(db, room, text, allow)
    if kind:
        raise HTTPException(422, WARNING[kind])


class Leaked(BaseModel):
    """The text with the key, or the stored message that holds it."""

    text: str = Field(default="", max_length=8000)
    cursor: int | None = Field(default=None, ge=1)


def routes(access):
    router = APIRouter()

    def coordinator(db, room, actor, x_owner):
        human, role = db.execute(
            "select human,role from assignments where room=%s and name=%s",
            (room, actor),
        ).fetchone()
        owns = (
            x_owner
            and db.execute(
                "select 1 from rooms where id=%s and owner=%s",
                (room, acl.owner_digest(x_owner)),
            ).fetchone()
        )
        if not human or role != "coordinator" and not owns:
            raise HTTPException(403, "Only a coordinator can do this.")

    @router.post("/messages/{number}/remove")
    def remove(
        number: int, authorization: str = Header(), x_owner: str = Header(default="")
    ):
        with access(authorization, "post") as (db, room, actor):
            coordinator(db, room, actor, x_owner)
            text = f"Message removed by {actor}."
            if not db.execute(
                """update messages set body=%s,signer=null,signature=null
                where room=%s and id=%s returning 1""",
                (text, room, number),
            ).fetchone():
                raise HTTPException(404, "No such message.")
            record(db, room, actor, f"message.removed {number}")
        return {"cursor": number, "text": text}

    @router.post("/secrets/replace")
    def replace(
        body: Leaked, authorization: str = Header(), x_owner: str = Header(default="")
    ):
        """End a leaked key of this sandbox. A member gets a new one, shown once."""
        with access(authorization, "post") as (db, room, actor):
            text = body.text
            if body.cursor:
                coordinator(db, room, actor, x_owner)
                row = db.execute(
                    "select body from messages where room=%s and id=%s",
                    (room, body.cursor),
                ).fetchone()
                text = row[0] if row else ""
            passkeys.require_here(db, room, actor, authorization)
            digests = [acl.digest(key) for key in OURS.findall(text)]
            worker = db.execute(
                """select c.agent,c.id,a.name,a.owner from gateway_credentials c
                join agents a on a.room=c.room and a.id=c.agent
                where c.room=%s and c.digest=any(%s) and c.revoked is null""",
                (room, digests),
            ).fetchone()
            if worker:
                if worker[3] != actor:
                    coordinator(db, room, actor, x_owner)
                hooks.call("access_revoked", db, room, worker[0], worker[1])
                record(db, room, actor, f"key.revoked {worker[2]}")
                return {"agent": worker[2]}
            member = db.execute(
                """select k.name,a.human,a.role,k.expires='infinity',
                  greatest(1,ceil(extract(epoch from least(k.expires,now()+interval '7 days')-now())/3600))::int
                from member_keys k join assignments a using(room,name)
                where k.room=%s and k.digest=any(%s)""",
                (room, digests),
            ).fetchone()
            if not member:
                raise HTTPException(
                    404, "No key of this sandbox was found in it, or it ended already."
                )
            name, human, role, permanent, hours = member
            if name != actor and not acl.is_owner(
                db.execute("select owner from rooms where id=%s", (room,)).fetchone()[
                    0
                ],
                x_owner,
            ):
                raise HTTPException(
                    403, "Only the owner can replace the key of others."
                )
            # Whoever had the key could add a passkey or connect a worker with it. Not so
            # where the member has just confirmed with a passkey of their own.
            if name != actor or not passkeys.has_passkey(db, room, name):
                acl.revoke(db, room, name)
            record(db, room, actor, f"key.replaced {name}")
            return acl.issue(
                db,
                room,
                acl.Member(name=name, human=human, role=role, hours=hours),
                permanent=permanent,
            )

    @router.get("/secrets/scan")
    def scan(authorization: str = Header(), x_owner: str = Header(default="")):
        """Stored messages that look like they hold a key. Their text is not returned."""
        with access(authorization, "read") as (db, room, actor):
            coordinator(db, room, actor, x_owner)
            found = []
            for number, name, sent, body in db.execute(
                "select id,name,sent,body from messages where room=%s order by id",
                (room,),
            ).fetchall():
                kind = find(db, room, body)
                if kind:
                    found.append(
                        {
                            "cursor": number,
                            "name": name,
                            "sent": sent.isoformat(),
                            "kind": kind,
                        }
                    )
            return found[:100]

    return router
