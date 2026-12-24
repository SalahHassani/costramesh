"""Explicit, versioned workspace knowledge with access-checked evidence."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

import grants
import knowledge_index
from access_control import protected

SCHEMA = """
create table knowledge_entries(
 room bigint not null, id uuid not null, owner text not null,
 visibility text not null check(visibility in ('private','sandbox')),
 challenges uuid, created timestamptz not null default now(), primary key(room,id),
 foreign key(room,owner) references assignments(room,name) on delete cascade,
 foreign key(room,challenges) references knowledge_entries(room,id));
create table knowledge_versions(
 room bigint not null, entry uuid not null, version int not null, title text not null,
 content text not null, kind text not null, language text not null,
 created timestamptz not null default now(), primary key(room,entry,version),
 foreign key(room,entry) references knowledge_entries(room,id) on delete cascade);
create table knowledge_evidence(
 room bigint not null, entry uuid not null, version int not null,
 file text not null, file_version int not null,
 primary key(room,entry,version,file,file_version),
 foreign key(room,entry,version) references knowledge_versions(room,entry,version) on delete cascade,
 foreign key(room,file,file_version) references versions(room,id,version) on delete cascade);
"""


class Evidence(BaseModel):
    file: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


class Version(BaseModel):
    title: str = Field(max_length=180, pattern=r"\S")
    content: str = Field(max_length=8000, pattern=r"\S")
    kind: Literal["finding", "verified", "assumption", "question", "decision"] = (
        "finding"
    )
    language: str = Field(default="", max_length=35)
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    details: knowledge_index.Details = Field(default_factory=knowledge_index.Details)


class Entry(Version):
    visibility: Literal["private", "sandbox"] = "private"
    challenges: UUID | None = None


class Update(Version):
    version: int = Field(ge=1)


def permitted(db, room, actor, permission):
    row = db.execute(
        """select a.human,exists(select 1 from agents g where g.room=a.room and g.worker=a.name
           and g.shared and g.config->'permissions' ? %s)
        from assignments a where a.room=%s and a.name=%s""",
        (permission, room, actor),
    ).fetchone()
    if not row or not any(row):
        raise HTTPException(403, "The agent lacks permission to access knowledge.")


def find_entry(db, room, actor, eid):
    row = db.execute(
        """select owner,visibility,challenges from knowledge_entries
        where room=%s and id=%s and (visibility='sandbox' or owner=%s)""",
        (room, eid, actor),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row


def read_evidence(db, room, actor, eid, version, rights=None):
    if rights is None:
        rights = grants.rights(db, room, actor)
    return [
        {"file": file, "version": version_number}
        for file, version_number in db.execute(
            """select file,file_version from knowledge_evidence
            where room=%s and entry=%s and version=%s order by file,file_version""",
            (room, eid, version),
        )
        if rights.get(file, {}).get("readable")
    ]


def search(
    db,
    room,
    actor,
    query,
    limit=20,
    *,
    shared_only=False,
    category="",
    language="",
    task="",
):
    versions = db.execute(
        """with request as (select %s::text as raw, websearch_to_tsquery('simple',%s) as query)
        select e.id,v.version,v.title,v.content,v.kind,v.language,e.owner,e.visibility,
          e.challenges,v.details,a.decision
        from knowledge_entries e join lateral (
            select version,title,content,kind,language,created,details from knowledge_versions n
            where n.room=e.room and n.entry=e.id order by n.version desc limit 1
        ) v on true
        left join lateral(select decision from knowledge_assessments r
            where r.room=e.room and r.entry=e.id and r.version=v.version
            order by sequence desc limit 1) a on true
        cross join request req where e.room=%s and (e.visibility='sandbox' or (not %s and e.owner=%s))
          and a.decision is distinct from 'invalidate'
          and (not v.details ? 'expires' or (v.details->>'expires')::timestamptz>now())
          and (%s='' or v.details->>'category'=%s)
          and (%s='' or lower(v.language)=lower(%s))
          and (%s='' or v.details->'tasks' ? %s)
          and (req.raw='' or e.id::text=req.raw or
               to_tsvector('simple',v.title||' '||v.content||' '||coalesce(v.details->>'summary','')) @@ req.query)
        order by (e.id::text=req.raw) desc,
          ts_rank(to_tsvector('simple',v.title||' '||v.content||' '||coalesce(v.details->>'summary','')),req.query) desc,
          v.created desc,e.id limit %s""",
        (
            query,
            query,
            room,
            shared_only,
            actor,
            category,
            category,
            language,
            language,
            task,
            task,
            limit,
        ),
    ).fetchall()
    rights = grants.rights(db, room, actor) if versions else {}
    return [
        {
            "id": eid,
            "version": version,
            "title": title,
            "content": content,
            "kind": kind,
            "language": language,
            "owner": owner,
            "visibility": visibility,
            "challenges": challenge,
            "details": details,
            "review": review,
            "evidence": read_evidence(db, room, actor, eid, version, rights),
        }
        for eid, version, title, content, kind, language, owner, visibility, challenge, details, review in versions
    ]


def publish(db, room, actor, eid, version, visibility, body):
    rights = grants.rights(db, room, actor) if body.evidence else {}
    for item in body.evidence:
        if (
            not rights.get(item.file, {}).get("readable")
            or not db.execute(
                """select 1 from versions v join files f using(room,id)
            where v.room=%s and v.id=%s and v.version=%s and (not %s or not f.restricted)""",
                (room, item.file, item.version, visibility == "sandbox"),
            ).fetchone()
        ):
            raise HTTPException(422, "Evidence is unavailable for this visibility.")
    if body.details.tasks:
        known = {
            key
            for (key,) in db.execute(
                "select key from work_tasks where room=%s and key=any(%s)",
                (room, body.details.tasks),
            )
        }
        if set(body.details.tasks) - known:
            raise HTTPException(422, "A linked mission task does not exist.")
    db.execute(
        """insert into knowledge_versions(room,entry,version,title,content,kind,language,details)
        values(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            eid,
            version,
            body.title,
            body.content,
            body.kind,
            body.language,
            Jsonb(body.details.model_dump(mode="json", exclude_none=True)),
        ),
    )
    if visibility == "sandbox":
        knowledge_index.dirty(db, room)
    for item in body.evidence:
        db.execute(
            """insert into knowledge_evidence values(%s,%s,%s,%s,%s) on conflict do nothing""",
            (room, eid, version, item.file, item.version),
        )
    return {"id": eid, "version": version}


def routes(access):
    router = APIRouter(prefix="/knowledge")

    @router.get("")
    def retrieve(
        authorization: str = Header(),
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=20, ge=1, le=50),
        category: str = Query(default="", max_length=64),
        language: str = Query(default="", max_length=35),
        task: str = Query(default="", max_length=48),
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            return search(
                db,
                room,
                actor,
                q,
                limit,
                category=category,
                language=language,
                task=task,
            )

    @router.post("", status_code=201)
    def create(body: Entry, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.publish")
            if body.challenges:
                _, visibility, _ = find_entry(db, room, actor, body.challenges)
                if body.visibility == "sandbox" and visibility != "sandbox":
                    raise HTTPException(
                        422, "A shared entry must challenge shared knowledge."
                    )
            eid = uuid4()
            db.execute(
                "insert into knowledge_entries(room,id,owner,visibility,challenges) values(%s,%s,%s,%s,%s)",
                (room, eid, actor, body.visibility, body.challenges),
            )
            return publish(db, room, actor, eid, 1, body.visibility, body)

    @router.put("/{eid}")
    def revise(eid: UUID, body: Update, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.publish")
            owner, visibility, _ = find_entry(db, room, actor, eid)
            if owner != actor:
                raise HTTPException(403)
            current = db.execute(
                "select max(version) from knowledge_versions where room=%s and entry=%s",
                (room, eid),
            ).fetchone()[0]
            if current != body.version:
                raise HTTPException(409, "Reload the current knowledge entry.")
            return publish(db, room, actor, eid, current + 1, visibility, body)

    @router.get("/{eid}/versions")
    def history(
        eid: UUID,
        authorization: str = Header(),
        before: int = Query(default=2**31 - 1, ge=1),
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            find_entry(db, room, actor, eid)
            rows = db.execute(
                """select version,title,content,kind,language,created,details from knowledge_versions
                where room=%s and entry=%s and version<%s order by version desc limit 25""",
                (room, eid, before),
            ).fetchall()
            rights = grants.rights(db, room, actor)
            return [
                {
                    "version": v,
                    "title": t,
                    "content": c,
                    "kind": k,
                    "language": language,
                    "created": at,
                    "details": details,
                    "evidence": read_evidence(db, room, actor, eid, v, rights),
                }
                for v, t, c, k, language, at, details in rows
            ]

    return router
