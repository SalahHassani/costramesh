"""Stop a key before it is stored, and help to remove one that already is.

Keys of CostraMesh itself are always refused. Other forms can be sent anyway, because
the check can be wrong. Nothing here ever logs or returns the text that it refused."""

import re

from fastapi import APIRouter, Header, HTTPException

import access_control as acl
import redaction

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


def guard(db, room, text, allow=False):
    kind = refused(db, room, text, allow)
    if kind:
        raise HTTPException(422, WARNING[kind])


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
            db.execute(
                "insert into audit(room,actor,action) values(%s,%s,%s)",
                (room, actor, f"message.removed {number}"),
            )
        return {"cursor": number, "text": text}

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
