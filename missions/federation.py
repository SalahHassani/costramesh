"""One private notice stream per protected room. Never replay executable work."""

import hashlib
import hmac
import json
import os
import secrets
import time
from uuid import uuid4

import httpx
from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from missions import notice as missions
from security import plugins

SCHEMA = """
update assignments a set powers=a.powers || array['peer.read','peer.manage']
 from rooms r where a.room=r.id and r.security='key' and a.role='coordinator'
 and not ('peer.manage'=any(a.powers));
create table if not exists peer_links(
 room bigint primary key references rooms on delete cascade,
 local_id text unique not null, remote_id text, actor text not null,
 expires timestamptz not null, received integer not null default 0,
 foreign key(room,actor) references member_keys on delete cascade);
create table if not exists peer_items(
 room bigint references peer_links on delete cascade, incoming boolean,
 seq integer, payload jsonb, primary key(room,incoming,seq));
create table if not exists peer_nonces(
 room bigint references peer_links on delete cascade, nonce text,
 expires timestamptz not null, primary key(room,nonce));
"""
LIMIT = 100
PAGE = 16
CODE = r"^[a-f0-9]{32}$"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Pair(Model):
    remote: str = Field(pattern=CODE)


class Publish(Pair):
    mission: str = Field(pattern=CODE)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    seen: int = Field(ge=0, le=LIMIT)
    previous: int = Field(ge=0, le=LIMIT)


class Item(Model):
    seq: int = Field(ge=1, le=LIMIT)
    seen: int = Field(ge=0, le=LIMIT)
    mission: str = Field(pattern=CODE)
    revision: int = Field(ge=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    text: str = Field(min_length=1, max_length=512)


class Pull(Model):
    source: str = Field(pattern=CODE)
    target: str = Field(pattern=CODE)
    after: int = Field(ge=0, le=LIMIT)
    nonce: str = Field(pattern=CODE)
    at: int


class Batch(Model):
    end: int = Field(ge=0, le=LIMIT)
    head: int = Field(ge=0, le=LIMIT)
    items: list[Item | None] = Field(max_length=PAGE)
    withdrawn: list[int] = Field(max_length=LIMIT)


def config():
    key = os.getenv("MESH_PEER_SECRET", "")
    port = os.getenv("MESH_PEER_PORT", "")
    if (
        len(key) < 32
        or len(port) > 5
        or not port.isascii()
        or not port.isdigit()
        or not 1024 <= int(port) <= 65535
    ):
        raise HTTPException(
            503, "Configure a local peer port and shared secret on both installations."
        )
    return int(port), key.encode()


def tag(key, label, body):
    return hmac.digest(key, label.encode() + b"\n" + body, "sha256").hex()


def wire(model):
    return json.dumps(
        model.model_dump(), sort_keys=True, separators=(",", ":")
    ).encode()


def request_page(query):
    port, key = config()
    try:
        with httpx.Client(timeout=4, trust_env=False, follow_redirects=False) as http:
            body = wire(query)
            with http.stream(
                "POST",
                f"http://127.0.0.1:{port}/peer/v1/pull",
                headers={
                    "Content-Type": "application/json",
                    "X-Mesh-Tag": tag(key, "pull", body),
                },
                content=body,
            ) as response:
                response.raise_for_status()
                raw = bytearray()
                for part in response.iter_bytes():
                    if len(raw) + len(part) > 131072:
                        raise ValueError
                    raw.extend(part)
                if not hmac.compare_digest(
                    response.headers.get("X-Mesh-Tag", "").encode(),
                    tag(key, query.nonce, raw).encode(),
                ):
                    raise ValueError
                return Batch.model_validate_json(bytes(raw))
    except (ValueError, httpx.HTTPError, ValidationError) as exc:
        raise HTTPException(
            502, "Peer unavailable or enrollment mismatched. No changes applied."
        ) from exc


def link(db, room, actor):
    row = db.execute(
        """select local_id,remote_id,received,expires from peer_links
        where room=%s and actor=%s and expires>clock_timestamp()""",
        (room, actor),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Open a current link first.")
    return row


def head(db, room):
    return db.execute(
        "select coalesce(max(seq),0) from peer_items where room=%s and not incoming",
        (room,),
    ).fetchone()[0]


def permitted(db, room, actor, mid, policy):
    s, _ = missions.load(db, room, actor, mid, policy)
    if (
        s["status"] != "accepted"
        or s["stale"]
        or (
            s["sources"]
            and db.execute(
                "select 1 from files where room=%s and id=any(%s) and restricted",
                (room, s["sources"]),
            ).fetchone()
        )
    ):
        raise HTTPException(
            403,
            "Only current accepted notices with unrestricted sources may leave this room.",
        )
    return s


def export_page(db, room, actor, after, policy):
    last = head(db, room)
    if after > last:
        raise HTTPException(409, "Peer history regressed. Re-enroll both sides.")
    end = min(last, after + PAGE)
    items = []
    withdrawn = []
    for seq, payload in db.execute(
        "select seq,payload from peer_items where room=%s and not incoming and seq<=%s order by seq",
        (room, end),
    ):
        if payload:
            try:
                s = permitted(db, room, actor, payload["mission"], policy)
                if (
                    s["digest"] != payload["digest"]
                    or s["revision"] != payload["revision"]
                ):
                    payload = None
            except HTTPException:
                payload = None
        if not payload:
            withdrawn.append(seq)
        if seq > after:
            items.append(payload)
    return Batch(end=end, head=last, items=items, withdrawn=withdrawn)


def validate_page(page, after, local_head):
    expected = min(page.head, after + PAGE)
    if (
        page.end != expected
        or len(page.items) != page.end - after
        or any(not 1 <= n <= page.end for n in page.withdrawn)
    ):
        raise HTTPException(409, "History gap. Retry from the saved cursor.")
    for seq, item in enumerate(page.items, after + 1):
        if (item is None) != (seq in page.withdrawn):
            raise HTTPException(409, "Invalid withdrawal")
        if item and (
            item.seq != seq
            or item.seen > local_head
            or not item.text.isprintable()
            or hashlib.sha256(item.text.encode()).hexdigest() != item.digest
        ):
            raise HTTPException(409, "Invalid notice or event order")


def apply_page(db, room, after, page):
    validate_page(page, after, head(db, room))
    for seq, item in enumerate(page.items, after + 1):
        db.execute(
            "insert into peer_items values(%s,true,%s,%s)",
            (room, seq, Jsonb(item.model_dump()) if item else None),
        )
    db.execute(
        "update peer_items set payload=null where room=%s and incoming and seq=any(%s)",
        (room, page.withdrawn),
    )
    db.execute("update peer_links set received=%s where room=%s", (page.end, room))


def summary(db, room, actor):
    local, remote, received, expires = link(db, room, actor)
    rows = db.execute(
        "select incoming,payload from peer_items where room=%s and payload is not null order by seq desc",
        (room,),
    ).fetchall()
    ours = [p for incoming, p in rows if not incoming]
    theirs = [p for incoming, p in rows if incoming]
    conflict = bool(
        ours
        and theirs
        and ours[0]["digest"] != theirs[0]["digest"]
        and ours[0]["seen"] < theirs[0]["seq"]
        and theirs[0]["seen"] < ours[0]["seq"]
    )
    return {
        "local": local,
        "remote": remote,
        "received": received,
        "expires": expires,
        "published": head(db, room),
        "ours": ours,
        "theirs": theirs,
        "conflict": conflict,
    }


def peer_actor(db, query, policy):
    row = db.execute(
        """select r.id,a.name,a.powers,a.role,r.security from peer_links l
        join rooms r on r.id=l.room join assignments a on a.room=r.id and a.name=l.actor
        join member_keys k on k.room=r.id and k.name=a.name
        where l.local_id=%s and l.remote_id=%s and a.human and r.security='key'
        and least(r.expires,k.expires,l.expires)>clock_timestamp() for update of r""",
        (query.target, query.source),
    ).fetchone()
    if (
        not row
        or not policy.check(row[1:], "peer.manage", row[0])
        or not policy.check(row[1:], "mission.read", row[0])
    ):
        raise HTTPException(403)
    return row[0], row[1]


def routes(access, store, policy):
    router = APIRouter()

    @router.post("/peer/v1/pull")
    def pull(query: Pull, x_mesh_tag: str = Header(default="")):
        from fastapi import Response

        _, key = config()
        if abs(time.time() - query.at) > 30 or not hmac.compare_digest(
            x_mesh_tag.encode(), tag(key, "pull", wire(query)).encode()
        ):
            raise HTTPException(403)
        with store.connect() as db:
            room, actor = peer_actor(db, query, policy)
            db.execute(
                "delete from peer_nonces where room=%s and expires<=now()", (room,)
            )
            if not db.execute(
                "insert into peer_nonces values(%s,%s,now()+interval '90 seconds') on conflict do nothing",
                (room, query.nonce),
            ).rowcount:
                raise HTTPException(409, "Duplicate pull")
            batch = export_page(db, room, actor, query.after, policy)
            raw = wire(batch)
            return Response(
                raw,
                media_type="application/json",
                headers={
                    "X-Mesh-Tag": tag(key, query.nonce, raw),
                    "Cache-Control": "no-store",
                },
            )

    @router.get("/federation")
    def overview(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "peer.read") as (db, room, actor):
            check(db, room, x_owner)
            if not db.execute(
                "select 1 from peer_links where room=%s and actor=%s and expires>now()",
                (room, actor),
            ).fetchone():
                try:
                    config()
                except HTTPException:
                    return {"local": None, "enabled": False}
                return {"local": None, "enabled": True}
            return summary(db, room, actor)

    def check(db, room, token):
        if not db.execute(
            "select 1 from rooms where id=%s and security='key'", (room,)
        ).fetchone():
            raise HTTPException(403, "Protected rooms only")
        plugins.owner(db, room, token)

    @router.post("/federation/open")
    def enroll(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            config()
            db.execute(
                "delete from peer_links where room=%s and expires<=now()", (room,)
            )
            if not db.execute(
                """insert into peer_links(room,actor,local_id,expires)
                select room,name,%s,least(expires,now()+interval '24 hours') from member_keys
                where room=%s and name=%s on conflict do nothing""",
                (uuid4().hex, room, actor),
            ).rowcount:
                raise HTTPException(409, "An enrollment already exists.")
            return summary(db, room, actor)

    @router.post("/federation/pair")
    def pair(
        body: Pair, authorization: str = Header(), x_owner: str = Header(default="")
    ):
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            local, remote, _, _ = link(db, room, actor)
            if local == body.remote or remote:
                raise HTTPException(409, "Use a different, unpaired room.")
            db.execute(
                "update peer_links set remote_id=%s where room=%s", (body.remote, room)
            )
            return summary(db, room, actor)

    @router.post("/federation/publish")
    def publish(
        body: Publish, authorization: str = Header(), x_owner: str = Header(default="")
    ):
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            _, remote, seen, _ = link(db, room, actor)
            prev = head(db, room)
            if (
                remote != body.remote
                or seen != body.seen
                or prev != body.previous
                or prev >= LIMIT
            ):
                raise HTTPException(409, "Refresh the link or renew a full stream.")
            s = permitted(db, room, actor, body.mission, policy)
            if s["digest"] != body.digest:
                raise HTTPException(409, "Notice changed")
            item = Item(
                seq=prev + 1,
                seen=seen,
                mission=s["id"],
                revision=s["revision"],
                digest=s["digest"],
                text=s["draft"],
            )
            db.execute(
                "insert into peer_items values(%s,false,%s,%s)",
                (room, prev + 1, Jsonb(item.model_dump())),
            )
            return summary(db, room, actor)

    @router.post("/federation/withdraw/{seq}")
    def withdraw(
        seq: int, authorization: str = Header(), x_owner: str = Header(default="")
    ):
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            link(db, room, actor)
            if not db.execute(
                "update peer_items set payload=null where room=%s and not incoming and seq=%s",
                (room, seq),
            ).rowcount:
                raise HTTPException(404)
            return summary(db, room, actor)

    @router.post("/federation/close")
    def close(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "peer.manage") as (db, room, _actor):
            check(db, room, x_owner)
            db.execute("delete from peer_links where room=%s", (room,))
            return {"local": None}

    @router.post("/federation/sync")
    def sync(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            local, remote, after, _ = link(db, room, actor)
            if not remote:
                raise HTTPException(409, "Pair first")
        query = Pull(
            source=local,
            target=remote,
            after=after,
            nonce=secrets.token_hex(16),
            at=int(time.time()),
        )
        page = request_page(query)
        with access(authorization, "peer.manage") as (db, room, actor):
            check(db, room, x_owner)
            if link(db, room, actor)[:3] != (local, remote, after):
                raise HTTPException(409, "Link changed during transfer")
            apply_page(db, room, after, page)
            return {**summary(db, room, actor), "more": page.end < page.head}

    return router
