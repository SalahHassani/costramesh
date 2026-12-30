"""A read-only, signed page about one accepted mission, for people without an account.

The receipt is built from a list of allowed facts, never by removing fields from the
private records. Results, notes, constraints, prompts, messages and file content are not
on that list. Titles, names and check commands are, after anything that looks like a key,
address or folder was removed, and the publisher sees the exact content before it goes out.

What is published is stored as signed text. The link holds a random value, of which only
the digest is stored.
"""

import hashlib
import json
import logging
import re
import secrets
import uuid
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

import audit_chain
import deliverable
import footprint
import passkeys
import redaction
from access_control import protected
from verify_receipt import FORMAT

SCHEMA = """
create table mission_receipts(
 room bigint not null references rooms on delete cascade, id uuid not null,
 token bytea not null unique, decision uuid not null, body text not null,
 key text not null, signature text not null, actor text not null,
 created timestamptz not null default clock_timestamp(),
 expires timestamptz not null, revoked timestamptz,
 primary key(room,id));
"""
VERIFIER = str(Path(__file__).with_name("verify_receipt.py"))
# Private places and addresses that are no credential, so redaction keeps them.
PLACES = re.compile(
    r"[a-z][a-z0-9+.-]*://\S+"
    r"|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|~[\\/]\S*"
    r"|(?<![\w.])(?:[a-z]:)?(?:[\\/][\w.@-]+){2,}[\\/]?"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:internal|local|lan|corp)\b(?::\d+)?",
    re.IGNORECASE,
)
SHORT = 300
PUBLIC_HEADERS = {
    "Cache-Control": "no-store",
    # The link is the permission to read, so no other site may learn it.
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}
LINK = re.compile(r"(/receipt/)[A-Za-z0-9_-]{43}")


def clean(text):
    """One line of text that may be public: no keys, addresses or folders."""
    text = PLACES.sub(redaction.MARK, redaction.redact(str(text or "")))
    return " ".join(text.split())[:SHORT]


class HideLinks(logging.Filter):
    """Keep receipt links out of the request log, which more people may read."""

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(
                LINK.sub(r"\1[link]", value) if isinstance(value, str) else value
                for value in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(HideLinks())


def signing_key():
    key = audit_chain.private_key(create=True)
    if not key:
        raise HTTPException(503, "Set MESH_AUDIT_KEY to sign receipts.")
    return key


class Names:
    """Real names, or numbered labels that stay the same within one receipt."""

    def __init__(self, shown, kind):
        self.shown, self.kind, self.seen = shown, kind, {}

    def __call__(self, name):
        if name is None:
            return None
        if self.shown:
            return clean(name)
        return self.seen.setdefault(name, f"{self.kind} {len(self.seen) + 1}")


def statement(db, room, names=True, titles=True):
    """The public facts of the accepted mission, and the decision that they are about."""
    protected(db, room)
    accepted = deliverable.latest(db, room)
    manifest, _ = deliverable.build(db, room)
    person, agent = Names(names, "Person"), Names(names, "Agent")
    called = dict(
        db.execute("select id::text,name from agents where room=%s", (room,)).fetchall()
    )
    given = {item["task"]: item for item in manifest["tasks"]}
    tasks, labels, approvals = [], {}, []
    for number, entry in enumerate(accepted["record"]["tasks"], 1):
        key = entry["task"]
        label = labels[key] = f"Task {number}"
        run = db.execute(
            """select agent::text from agent_runs where room=%s and task=%s
            and state in ('verifying','completed') order by created desc limit 1""",
            (room, key),
        ).fetchone()
        reviews = []
        for review in given[key]["reviews"]:
            row = db.execute(
                """select reviewer::text,verdict,resolution,resolver from agent_reviews
                where room=%s and id=%s""",
                (room, review["id"]),
            ).fetchone()
            if row:
                reviews.append(
                    {
                        "reviewer": agent(called.get(row[0], row[0])),
                        "verdict": row[1],
                        "resolution": row[2],
                        "resolved_by": person(row[3]),
                    }
                )
        sources: list = []
        hidden = 0
        seen = set()
        for item in footprint.produced(db, room, key)["files"]:
            found = db.execute(
                "select restricted from files where room=%s and id=%s",
                (room, item["file"]),
            ).fetchone()
            if not found or found[0]:
                hidden += 1
            elif (item["file"], item["version"]) not in seen:
                seen.add((item["file"], item["version"]))
                sources.append(
                    {
                        "name": clean(item["name"])
                        if titles
                        else f"File {len(sources) + 1}",
                        "version": item["version"],
                        "sha256": item["sha256"],
                    }
                )
        for tool, approver, state in db.execute(
            """select tool,approver,state from tool_executions where room=%s and task=%s
            and approver is not null order by created,id""",
            (room, key),
        ):
            approvals.append(
                {
                    "task": label,
                    "tool": clean(tool) if titles else "Tool",
                    "approver": person(approver),
                    "state": state,
                }
            )
        checks = [item for item in manifest["checks"] if item["task"] == key]
        tasks.append(
            {
                "task": label,
                "title": clean(entry["title"]) if titles else None,
                "done_by": agent(called.get(run[0], run[0])) if run else None,
                "accepted_by": person(entry["accepted_by"]),
                "reviews": reviews,
                "checks": [
                    {
                        "name": None
                        if not item["command"]
                        else clean(item["command"])
                        if titles
                        else f"Check {index}",
                        "state": item["state"],
                        "how": item["how"],
                    }
                    for index, item in enumerate(checks, 1)
                ],
                "sources": sources,
                "sources_left_out": hidden,
            }
        )
    limitations = [
        "The signature shows what this server recorded, not that the work is right.",
        "Results, comments, instructions, messages and file content are not included.",
        (
            "Automatic removal of private text can miss things. The publisher saw this "
            "content before publishing it."
        ),
        *manifest["limitations"],
    ]
    facts = {
        "mission": {
            "revision": accepted["mission"],
            "objective": clean(accepted["record"]["objective"]) if titles else None,
        },
        "accepted": {
            "by": person(accepted["by"]),
            "at": accepted["at"].astimezone(UTC).isoformat(),
            "record_sha256": accepted["digest"],
        },
        "tasks": tasks,
        "approvals": approvals,
        "cost": manifest["costs"],
        "left_out": len(manifest["left_out"]),
        "limitations": limitations,
    }
    return facts, accepted["decision"]


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The digest of the preview, so nothing goes out that nobody looked at.
    seen: str = Field(max_length=64)
    days: int = Field(default=30, ge=1, le=365)
    names: bool = True
    titles: bool = True


def row_of(store, token):
    """The stored receipt of a link that is still good. Every other link looks the same."""
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        with store.read_transaction() as db:
            row = db.execute(
                """select c.body,c.key,c.signature,exists(select 1 from mission_acceptances d
                  where d.room=c.room and d.id=c.decision and d.reopened is not null)
                from mission_receipts c join rooms r on r.id=c.room
                where c.token=%s and c.revoked is null and c.expires>clock_timestamp()
                  and (r.expires is null or r.expires>now())""",
                (hashlib.sha256(token.encode()).digest(),),
            ).fetchone()
        if row:
            return row
    raise HTTPException(404, "There is no receipt at this link.", PUBLIC_HEADERS)


def cells(values):
    return "".join(f"<td>{escape(str(value))}</td>" for value in values)


def table(head, lines):
    if not lines:
        return "<p>None recorded.</p>"
    heads = "".join(f"<th>{escape(name)}</th>" for name in head)
    body = "".join(f"<tr>{cells(line)}</tr>" for line in lines)
    return f"<table><tr>{heads}</tr>{body}</table>"


def page(token, facts, key, signature, withdrawn):
    """The signed facts as HTML. Every value is escaped, and the page runs no script."""
    accepted = facts["accepted"]
    title = facts["mission"]["objective"] or "Mission receipt"
    parts = [f"<h1>{escape(title)}</h1>"]
    if withdrawn:
        parts.append(
            "<p class=alert>The acceptance was withdrawn after this receipt was made.</p>"
        )
    parts.append(
        f"<p>Accepted by {escape(accepted['by'])} at {escape(accepted['at'])}. "
        f"Valid until {escape(facts['expires'])}.</p>"
    )
    for task in facts["tasks"]:
        name = task["task"] + (f": {task['title']}" if task["title"] else "")
        parts.append(
            f"<h2>{escape(name)}</h2><p>Done by {escape(task['done_by'] or 'a person')}. "
            f"Accepted by {escape(task['accepted_by'] or 'nobody')}.</p><h3>Tests</h3>"
            + table(
                ("Check", "Result", "How"),
                [
                    (c["name"] or "No check", c["state"], c["how"])
                    for c in task["checks"]
                ],
            )
            + "<h3>Reviews</h3>"
            + table(
                ("Reviewer", "Verdict", "Resolution"),
                [
                    (r["reviewer"], r["verdict"] or "none", r["resolution"] or "")
                    for r in task["reviews"]
                ],
            )
            + "<h3>Sources</h3>"
            + table(
                ("File", "Version", "SHA-256"),
                [(s["name"], s["version"], s["sha256"]) for s in task["sources"]],
            )
        )
        if task["sources_left_out"]:
            parts.append(f"<p>Restricted: {task['sources_left_out']} not shown.</p>")
    parts.append(
        "<h2>Approvals of tool calls</h2>"
        + table(
            ("Task", "Tool", "Approved by", "State"),
            [
                (a["task"], a["tool"], a["approver"], a["state"])
                for a in facts["approvals"]
            ],
        )
        + "<h2>Cost</h2>"
        + table(
            ("Basis", "Attempts", "US dollars", "Tokens"),
            [
                (basis, c["attempts"], c["usd"] or "unknown", c["tokens"])
                for basis, c in facts["cost"].items()
            ],
        )
        + "<h2>Limits of this receipt</h2><ul>"
        + "".join(f"<li>{escape(line)}</li>" for line in facts["limitations"])
        + "</ul><h2>Signature</h2>"
        f"<p>Key: <code>{escape(key)}</code></p>"
        f"<p>Signature: <code>{escape(signature)}</code></p>"
        "<p>This page is shown by the server that signed it. To check it yourself, "
        f'download the <a href="/receipt/{token}.json" download="receipt.json">receipt</a>'
        ' and the <a href="/receipt/verify.py">checker</a>, ask the owner for their key '
        "by another way, and run <code>python verify_receipt.py receipt.json "
        "--public-key KEY</code>.</p>"
    )
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>"
        ":root{color-scheme:light dark}body{font:16px/1.5 system-ui;margin:0 auto;"
        "max-width:52rem;padding:1rem;overflow-wrap:anywhere}table{border-collapse:"
        "collapse;width:100%}td,th{border:1px solid #8886;padding:.3rem .6rem;"
        "text-align:left;vertical-align:top}.alert{border:2px solid #c33;padding:.6rem}"
        "</style></head><body>" + "".join(parts) + "</body></html>"
    )


def routes(access, store):
    router = APIRouter()

    @router.get("/receipts/preview")
    def preview(names: bool = True, titles: bool = True, authorization: str = Header()):
        key = signing_key()
        with access(authorization, "mission.observe") as (db, room, _):
            facts, _ = statement(db, room, names, titles)
        shown = {**facts, "expires": "the day that you choose"}
        return {
            "statement": facts,
            "page": page(
                "", shown, audit_chain.public(key), "made on publishing", False
            ),
            "digest": digest(facts),
            "key": audit_chain.public(key),
        }

    @router.post("/receipts")
    def publish(body: Publish, authorization: str = Header()):
        key = signing_key()
        token, rid = secrets.token_urlsafe(32), uuid.uuid4()
        with access(authorization, "mission.manage") as (db, room, actor):
            passkeys.require_here(db, room, actor, authorization)
            facts, decision = statement(db, room, body.names, body.titles)
            if digest(facts) != body.seen:
                raise HTTPException(409, "The content changed. Look at it again.")
            now = datetime.now(UTC)
            expires = now + timedelta(days=body.days)
            text = canonical(
                {
                    **facts,
                    "receipt": str(rid),
                    "issued": now.isoformat(),
                    "expires": expires.isoformat(),
                }
            )
            signature = b64encode(key.sign(f"{FORMAT}\n{text}".encode())).decode()
            db.execute(
                """insert into mission_receipts(room,id,token,decision,body,key,signature,
                actor,expires) values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    room,
                    rid,
                    hashlib.sha256(token.encode()).digest(),
                    decision,
                    text,
                    audit_chain.public(key),
                    signature,
                    actor,
                    expires,
                ),
            )
        return {
            "id": str(rid),
            # Shown once. Only its digest is stored.
            "path": f"/receipt/{token}",
            "expires": expires.isoformat(),
            "key": audit_chain.public(key),
        }

    @router.get("/receipts")
    def listing(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            found = db.execute(
                """select id::text,actor,created,expires,
                case when revoked is not null then 'revoked'
                  when expires<=clock_timestamp() then 'expired' else 'open' end
                from mission_receipts where room=%s order by created desc""",
                (room,),
            ).fetchall()
        names = ("id", "by", "created", "expires", "state")
        return [dict(zip(names, row, strict=True)) for row in found]

    @router.post("/receipts/{rid}/revoke")
    def revoke(rid: uuid.UUID, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            if not db.execute(
                """update mission_receipts set revoked=coalesce(revoked,clock_timestamp())
                where room=%s and id=%s returning 1""",
                (room, rid),
            ).fetchone():
                raise HTTPException(404, "No such receipt.")
        return {"state": "revoked"}

    @router.get("/receipt/verify.py")
    def verifier():
        return FileResponse(VERIFIER, media_type="text/x-python")

    @router.get("/receipt/{token}.json")
    def document(token: str):
        body, key, signature, _ = row_of(store, token)
        found = {"format": FORMAT, "body": body, "key": key, "signature": signature}
        return Response(
            json.dumps(found), media_type="application/json", headers=PUBLIC_HEADERS
        )

    @router.get("/receipt/{token}")
    def shown(token: str):
        body, key, signature, withdrawn = row_of(store, token)
        return HTMLResponse(
            page(token, json.loads(body), key, signature, withdrawn),
            headers=PUBLIC_HEADERS,
        )

    return router
