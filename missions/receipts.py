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

from core import redaction
from core.work_records import event
from missions import deliverable
from security import audit_chain, passkeys
from security.access_control import protected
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
VERIFIER = str(Path(__file__).parents[1] / "verify_receipt.py")
# Private places and addresses that are no credential, and credentials on a command line
# that are too short or too loose for the redaction of stored text. Here it is better to
# remove too much.
PLACES = re.compile(
    r"[a-z][a-z0-9+.-]*://\S+"
    r"|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?<!\S)(?:-u|--user)[ =]\S+:\S+"
    r"|--[\w-]*(?:password|passwd|passphrase|pwd|secret|token|credential|key)s?[ =]\S+"
    r"|\b[\w-]*(?:password|passwd|passphrase|pwd|secret|token|credential|api[-_]?key)s?=\S+"
    r"|~[\\/]\S*"
    # Also right after an option of one letter, such as -I/home/name.
    r"|(?:(?<![\w.])|(?<=\s-[a-z]))(?:[a-z]:)?(?:[\\/]+(?:[\w.@+%~-]|\\ )+){2,}[\\/]?"
    r"|\blocalhost\b(?::\d+)?(?:/\S*)?"
    r"|\bwww\.\S+"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"
    r"|(?<![\w:])(?=[a-f:]*\d)(?=[\da-f:]*::|(?:[\da-f]{1,4}:){7})[\da-f:]{3,}(?![\w:])"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:internal|local|lan|corp)\b(?::\d+)?"
    r"|\b[\w-]+(?:\.[\w-]+)+:\d{2,5}\b",
    re.IGNORECASE,
)
SOURCE = "https://github.com/SalahHassani/costramesh/blob/main/verify_receipt.py"
SHORT, READ = 300, 1000
PUBLIC_HEADERS = {
    "Cache-Control": "no-store",
    # The link is the permission to read, so no other site may learn it.
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}
LINK = re.compile(r"(/receipt/)[A-Za-z0-9_-]{43}")


def clean(text):
    """One line of text that may be public: no keys, addresses or folders."""
    text = str(text or "")
    if len(text) > READ:
        # Only the start is shown. A word that the cut goes through is left out.
        text = (text[:READ].rsplit(None, 1) or [""])[0]
    text = PLACES.sub(redaction.MARK, redaction.redact(text))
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


def results(db, room, entry, label):
    """The exact files and code that were accepted, and how many may not be named."""
    files: list = []
    hidden = 0
    for item in entry.get("files") or []:
        row = db.execute(
            """select f.name,encode(sha256(v.content),'hex'),f.restricted
            from versions v join files f using(room,id)
            where v.room=%s and v.id=%s and v.version=%s""",
            (room, str(item.get("file") or item.get("id")), item["version"]),
        ).fetchone()
        if not row or row[2]:
            hidden += 1
            continue
        name = label(row[0], f"File {len(files) + 1}")
        files.append({"name": name, "version": item["version"], "sha256": row[1]})
    desk = entry.get("workspace")
    code = (
        desk
        and db.execute(
            """select number,digest from workspace_revisions
        where room=%s and workspace=%s and number=%s""",
            (room, desk["id"], desk["revision"]),
        ).fetchone()
    )
    return files, code and {"revision": code[0], "digest": code[1]}, hidden


def findings(db, room, cited, label):
    """The titles of the findings that a result cites. Their text stays private."""
    named: list = []
    for item in cited:
        row = db.execute(
            """select v.title from knowledge_versions v join knowledge_entries e
            on e.room=v.room and e.id=v.entry
            where v.room=%s and v.entry=%s and v.version=%s and e.visibility='sandbox'""",
            (room, item["id"], item["version"]),
        ).fetchone()
        if row:
            name = label(row[0], f"Finding {len(named) + 1}")
            named.append({"name": name, "version": item["version"]})
    return named, len(cited) - len(named)


def statement(db, room, names=True, titles=True):
    """The public facts of the accepted mission, and the decision that they are about."""
    protected(db, room)
    accepted = deliverable.latest(db, room)
    manifest, _ = deliverable.build(db, room)
    person, agent = Names(names, "Person"), Names(names, "Agent")
    called = dict(
        db.execute("select id::text,name from agents where room=%s", (room,)).fetchall()
    )
    members = db.execute("select name from assignments where room=%s", (room,))
    known = {*called.values(), *(name for (name,) in members)}
    # A title can name the people that the publisher chose to leave out.
    hide = re.compile(
        r"(?<!\w)(?:"
        + "|".join(map(re.escape, sorted(known, key=len)[::-1]))
        + r")(?!\w)",
        re.IGNORECASE,
    )

    def label(text, instead=None):
        """A title, name or command as it may be shown, or what stands in for it."""
        if not titles:
            return instead
        return clean(text if names or not known else hide.sub("[name]", str(text)))

    def handed_in(actor):
        """A program is no person, also when names are left out."""
        kind, _, name = (actor or "").partition(":")
        if kind == "agent":
            return agent(called.get(name, name))
        return actor if kind == "system" else person(actor)

    given = {item["task"]: item for item in manifest["tasks"]}
    entries = accepted["record"]["tasks"]
    labels = {entry["task"]: f"Task {n}" for n, entry in enumerate(entries, 1)}
    tasks, approvals = [], []
    for entry in entries:
        key = entry["task"]
        run = db.execute(
            """select agent::text,checkpoint->'submission'->'evidence' from agent_runs
            where room=%s and task=%s and state in ('verifying','completed')
            order by created desc limit 1""",
            (room, key),
        ).fetchone()
        # Work that no agent run made has only the name in its own record, if any.
        made = db.execute(
            """select actor from work_events where room=%s and task=%s
            and kind='task.completed' order by cursor desc limit 1""",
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
        files, code, hidden = results(db, room, entry, label)
        sources, unnamed = findings(db, room, (run and run[1]) or [], label)
        needs = db.execute(
            "select requires from work_dependencies where room=%s and task=%s",
            (room, key),
        ).fetchall()
        for tool, approver, state in db.execute(
            """select tool,approver,state from tool_executions where room=%s and task=%s
            and approver is not null order by created,id""",
            (room, key),
        ):
            approvals.append(
                {
                    "task": labels[key],
                    "tool": label(tool, "Tool"),
                    "approver": person(approver),
                    "state": state,
                }
            )
        checks = [item for item in manifest["checks"] if item["task"] == key]
        tasks.append(
            {
                "task": labels[key],
                "title": label(entry["title"]),
                "done_by": agent(called.get(run[0], run[0]))
                if run
                else handed_in(made and made[0]),
                "accepted_by": person(entry["accepted_by"]),
                "reviews": reviews,
                "checks": [
                    {
                        "name": item["command"]
                        and label(item["command"], f"Check {index}"),
                        "state": item["state"],
                        "how": item["how"],
                    }
                    for index, item in enumerate(checks, 1)
                ],
                "builds_on": sorted(labels[k] for (k,) in needs if k in labels),
                "sources": sources,
                "files": files,
                "code": code,
                "left_out": hidden + unnamed,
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
            "objective": label(accepted["record"]["objective"]),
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
            f"<h2>{escape(name)}</h2><p>Done by {escape(task['done_by'] or 'someone that was not recorded')}. "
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
            + "<h3>Made from</h3>"
            + table(
                ("Source", "Version"),
                [
                    *((f"The result of {name}", "") for name in task["builds_on"]),
                    *((s["name"], s["version"]) for s in task["sources"]),
                ],
            )
            + "<h3>Accepted files</h3>"
            + table(
                ("File", "Version", "SHA-256"),
                [
                    *((f["name"], f["version"], f["sha256"]) for f in task["files"]),
                    *(
                        [("Code", task["code"]["revision"], task["code"]["digest"])]
                        if task["code"]
                        else []
                    ),
                ],
            )
        )
        if task["left_out"]:
            parts.append(f"<p>Restricted: {task['left_out']} not shown.</p>")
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
        f' and the checker, <a href="{SOURCE}">verify_receipt.py</a>, from its public '
        "source. Ask the owner for their key by another way, and run "
        "<code>python verify_receipt.py receipt.json --public-key KEY</code>. It prints "
        'the signed content. This server has <a href="/receipt/verify.py">a copy of the '
        "checker</a>, which is only as trustworthy as the server.</p>"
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
            event(
                db,
                room,
                None,
                actor,
                "mission.receipt.published",
                receipt=str(rid),
                expires=expires.isoformat(),
                names=body.names,
                titles=body.titles,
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
        with access(authorization, "mission.manage") as (db, room, actor):
            row = db.execute(
                """select revoked from mission_receipts where room=%s and id=%s
                for update""",
                (room, rid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "No such receipt.")
            if not row[0]:
                db.execute(
                    """update mission_receipts set revoked=clock_timestamp()
                    where room=%s and id=%s""",
                    (room, rid),
                )
                event(
                    db, room, None, actor, "mission.receipt.revoked", receipt=str(rid)
                )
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
