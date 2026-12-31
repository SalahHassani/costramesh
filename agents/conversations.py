"""Persistent conversations with explicit thread visibility and cursor replay."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from core.work_records import member_is_human
from security import leaks
from security.access_control import protected

SCHEMA = """
create table conversations(
 room bigint not null, id uuid not null, owner text not null, title text not null,
 visibility text not null check(visibility in ('private','sandbox')),
 created timestamptz not null default now(), primary key(room,id),
 foreign key(room,owner) references assignments(room,name) on delete cascade);
create table conversation_agents(
 room bigint not null, conversation uuid not null, agent uuid not null, worker text,
 primary key(room,conversation,agent),
 foreign key(room,conversation) references conversations on delete cascade,
 foreign key(room,agent) references agents on delete cascade);
create table conversation_messages(
 room bigint not null, conversation uuid not null, cursor bigserial,
 author text not null, nonce text not null, kind text not null, text text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,conversation,cursor),
 unique(room,conversation,author,nonce), foreign key(room,conversation) references conversations on delete cascade);
"""
EventKind = Literal[
    "message",
    "proposal",
    "claim",
    "question",
    "finding",
    "artifact",
    "review",
    "blocker",
    "handoff",
    "decision",
    "completion",
]


class Create(BaseModel):
    title: str = Field(max_length=180, pattern=r"\S")
    visibility: Literal["private", "sandbox"] = "private"
    agents: list[UUID] = Field(default_factory=list, max_length=12)


class Post(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    text: str = Field(max_length=8000, pattern=r"\S")
    kind: EventKind = "message"
    allow: bool = False


def visible(db, room, actor, cid=None):
    rows = db.execute(
        """select c.id,c.title,c.owner,c.visibility,c.created from conversations c
        where c.room=%s and (%s::uuid is null or c.id=%s)
          and (c.owner=%s or (c.visibility='sandbox' and exists(
                select 1 from assignments a where a.room=c.room and a.name=%s and a.human))
            or exists(select 1 from conversation_agents ca join agents g
                  on g.room=ca.room and g.id=ca.agent
                where ca.room=c.room and ca.conversation=c.id and ca.worker=%s and g.worker=ca.worker
                  and g.config->'permissions' ? 'conversation.reply'
                  and (g.shared or g.owner=c.owner)))
        order by c.created desc,c.id limit 100""",
        (room, cid, cid, actor, actor, actor),
    ).fetchall()
    return [
        {
            "id": eid,
            "title": title,
            "owner": owner,
            "visibility": visibility,
            "created": time,
        }
        for eid, title, owner, visibility, time in rows
    ]


def require_thread(db, room, actor, cid):
    matches = visible(db, room, actor, cid)
    if not matches:
        raise HTTPException(404)
    return matches[0]


def history(db, room, cid, after=0, limit=100):
    rows = db.execute(
        """select cursor,author,kind,text,created from conversation_messages
        where room=%s and conversation=%s and cursor>%s order by cursor limit %s""",
        (room, cid, after, limit),
    )
    return [
        {
            "cursor": cursor,
            "author": author,
            "kind": kind,
            "text": text,
            "created": time,
        }
        for cursor, author, kind, text, time in rows
    ]


def append(db, room, cid, actor, key, kind, text):
    row = db.execute(
        """insert into conversation_messages(room,conversation,author,nonce,kind,text)
        values(%s,%s,%s,%s,%s,%s)
        on conflict(room,conversation,author,nonce) do nothing returning cursor""",
        (room, cid, actor, key, kind, text),
    ).fetchone()
    if row:
        return row[0]
    return db.execute(
        """select cursor from conversation_messages where room=%s and conversation=%s
        and author=%s and nonce=%s""",
        (room, cid, actor, key),
    ).fetchone()[0]


def routes(access):
    router = APIRouter(prefix="/conversations")

    @router.get("")
    def list_threads(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            return visible(db, room, actor)

    @router.post("", status_code=201)
    def create(body: Create, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            if not member_is_human(db, room, actor):
                raise HTTPException(
                    403, "A human participant must open the conversation."
                )
            cid = uuid4()
            db.execute(
                "insert into conversations(room,id,owner,title,visibility) values(%s,%s,%s,%s,%s)",
                (room, cid, actor, body.title, body.visibility),
            )
            for aid in set(body.agents):
                row = db.execute(
                    "select worker from agents where room=%s and id=%s and (shared or owner=%s)",
                    (room, aid, actor),
                ).fetchone()
                if not row:
                    raise HTTPException(404, "Agent unavailable.")
                db.execute(
                    "insert into conversation_agents values(%s,%s,%s,%s)",
                    (room, cid, aid, row[0]),
                )
            return require_thread(db, room, actor, cid)

    @router.get("/{cid}/messages")
    def read(
        cid: UUID,
        authorization: str = Header(),
        after: int = Query(default=0, ge=0, lt=2**63),
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            require_thread(db, room, actor, cid)
            return history(db, room, cid, after)

    @router.post("/{cid}/messages")
    def post(cid: UUID, body: Post, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            require_thread(db, room, actor, cid)
            leaks.guard(db, room, body.text, body.allow)
            if db.execute(
                "select 1 from conversations where room=%s and id=%s and purpose='mission'",
                (room, cid),
            ).fetchone():
                raise HTTPException(
                    409, "Send addressed mission messages through /runtime/messages."
                )
            return {
                "cursor": append(db, room, cid, actor, body.key, body.kind, body.text)
            }

    return router
