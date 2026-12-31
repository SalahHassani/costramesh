"""Version-scoped review, similarity and shared knowledge consolidation."""

import math
import re
from collections import defaultdict
from itertools import combinations
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from missions import planning
from security.access_control import protected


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


SCHEMA = """
alter table knowledge_versions add column details jsonb not null default '{}'::jsonb;
create index knowledge_lexical on knowledge_versions using gin(
 to_tsvector('simple',title||' '||content||' '||coalesce(details->>'summary','')));
create table knowledge_assessments(
 room bigint not null, entry uuid not null, version int not null, sequence bigserial,
 actor text not null, decision text not null, reason text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,entry,version,sequence),
 foreign key(room,entry,version) references knowledge_versions(room,entry,version) on delete cascade);
create table knowledge_vectors(
 room bigint not null, entry uuid not null, version int not null, model text not null,
 coordinates real[] not null, primary key(room,entry,version,model),
 foreign key(room,entry,version) references knowledge_versions(room,entry,version) on delete cascade);
create index knowledge_vectors_model on knowledge_vectors(room,model);
create table knowledge_consolidation(
 room bigint primary key references rooms on delete cascade, dirty boolean not null default true,
 snapshot jsonb not null default '{}'::jsonb, updated timestamptz, next_expiry timestamptz);
insert into knowledge_consolidation(room)
 select distinct room from knowledge_entries where visibility='sandbox';
"""
Description = Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")]
Coordinate = Annotated[float, Field(allow_inf_nan=False, ge=-10000, le=10000)]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: Description
    property: Description
    value: Description


class Details(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(default="", max_length=1200)
    category: str = Field(default="", max_length=64)
    tasks: list[planning.TaskKey] = Field(default_factory=list, max_length=12)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    expires: AwareDatetime | None = None
    claim: Claim | None = None


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    decision: Literal["verify", "invalidate", "resolve"]
    reason: str = Field(max_length=1000, pattern=r"\S")


class Vector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(pattern=r"^[a-zA-Z0-9._:/-]{1,80}$")
    values: list[Coordinate] = Field(min_length=8, max_length=1024)


def dirty(db, room):
    db.execute(
        """insert into knowledge_consolidation(room) values(%s)
        on conflict(room) do update set dirty=true""",
        (room,),
    )


def current_evidence(db, room, eid):
    return db.execute(
        """select v.version, case when last.decision='invalidate' then false
             when v.details ? 'expires' then (v.details->>'expires')::timestamptz>now()
             else true end
        from knowledge_versions v join knowledge_entries e on e.room=v.room and e.id=v.entry
        left join lateral(select decision from knowledge_assessments a
           where a.room=v.room and a.entry=v.entry and a.version=v.version
           order by sequence desc limit 1) last on true
        where v.room=%s and v.entry=%s and e.visibility='sandbox'
        order by v.version desc limit 1""",
        (room, eid),
    ).fetchone()


def fingerprint(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def related_rows(rows):
    prepared = []
    claims: dict[tuple[str, ...], dict[str, list[dict]]] = defaultdict(dict)
    for eid, version, title, content, kind, details in rows:
        words = frozenset(fingerprint(content).split()[:160])
        reference = {"id": str(eid), "version": version, "title": title}
        prepared.append((reference, words, kind))
        structured = details.get("claim")
        if structured:
            key = tuple(
                fingerprint(structured[field]) for field in ("subject", "property")
            )
            value = fingerprint(structured["value"])
            claims[key].setdefault(value, []).append(reference)
    duplicates: list[dict] = []
    for (left, first, _), (right, second, _) in combinations(prepared, 2):
        if len(duplicates) >= 30:
            break
        if (
            len(first | second) >= 4
            and len(first & second) / len(first | second) >= 0.8
        ):
            duplicates.append({"entries": [left, right], "match": "similar wording"})
    conflicts = [
        {
            "subject": key[0],
            "property": key[1],
            "claims": [
                {"value": value, "entries": refs[:12]} for value, refs in values.items()
            ],
        }
        for key, values in claims.items()
        if len(values) > 1
    ][:30]
    return {
        "entry_count": len(prepared),
        "recent": [ref for ref, _, _ in prepared[:12]],
        "decisions": [ref for ref, _, kind in prepared if kind == "decision"][:12],
        "possible_duplicates": duplicates,
        "possible_conflicts": conflicts,
    }


def consolidate(store):
    with store.connect() as db:
        row = db.execute(
            """select r.id from knowledge_consolidation k join rooms r on r.id=k.room
            where (k.dirty or k.next_expiry<=now()) and r.expires>now() order by k.updated nulls first,r.id
            limit 1 for update of r skip locked"""
        ).fetchone()
        if not row:
            return False
        room = row[0]
        if not db.execute(
            "select 1 from knowledge_consolidation where room=%s and (dirty or next_expiry<=now())",
            (room,),
        ).fetchone():
            return False
        rows = db.execute(
            """select e.id,v.version,v.title,v.content,v.kind,v.details
            from knowledge_entries e join lateral (
                select version,title,content,kind,details,created from knowledge_versions v
                where v.room=e.room and v.entry=e.id order by v.version desc limit 1
            ) v on true
            left join lateral(select decision from knowledge_assessments a
                where a.room=e.room and a.entry=e.id and a.version=v.version
                order by sequence desc limit 1) a on true
            where e.room=%s and e.visibility='sandbox' and a.decision is distinct from 'invalidate'
              and (not v.details ? 'expires' or (v.details->>'expires')::timestamptz>now())
            order by v.created desc,e.id limit 100""",
            (room,),
        ).fetchall()
        expiry = db.execute(
            """select min((v.details->>'expires')::timestamptz)
            from knowledge_entries e join lateral (select details from knowledge_versions v
                where v.room=e.room and v.entry=e.id order by version desc limit 1) v on true
            where e.room=%s and e.visibility='sandbox' and (v.details->>'expires')::timestamptz>now()""",
            (room,),
        ).fetchone()[0]
        db.execute(
            """update knowledge_consolidation set dirty=false,snapshot=%s,updated=clock_timestamp(),
            next_expiry=%s where room=%s""",
            (Jsonb(related_rows(rows)), expiry, room),
        )
        return True


def normalize(values):
    norm = math.sqrt(sum(item * item for item in values))
    if not norm:
        raise HTTPException(422, "A similarity vector must have a nonzero norm.")
    return [item / norm for item in values]


def find_similar(db, room, actor, vector, limit):
    requested = normalize(vector.values)
    rows = db.execute(
        """select e.id,v.version,v.title,e.visibility,x.coordinates
        from knowledge_vectors x
        join knowledge_entries e on e.room=x.room and e.id=x.entry
        join knowledge_versions v on v.room=x.room and v.entry=x.entry and v.version=x.version
        left join lateral(select decision from knowledge_assessments a
                where a.room=e.room and a.entry=e.id and a.version=v.version
                order by sequence desc limit 1) a on true
        where x.room=%s and x.model=%s and cardinality(x.coordinates)=%s and (e.visibility='sandbox' or e.owner=%s)
         and a.decision is distinct from 'invalidate'
         and (not v.details ? 'expires' or (v.details->>'expires')::timestamptz>now())
         and not exists(select 1 from knowledge_versions n where n.room=v.room and n.entry=v.entry
             and n.version>v.version)
        order by v.created desc,e.id limit 200""",
        (room, vector.model, len(requested), actor),
    ).fetchall()
    scored = [
        {
            "id": eid,
            "version": version,
            "title": title,
            "visibility": visibility,
            "similarity": round(
                sum(a * b for a, b in zip(requested, values, strict=True)), 6
            ),
        }
        for eid, version, title, visibility, values in rows
    ]
    return sorted(scored, key=lambda match: (-match["similarity"], str(match["id"])))[
        :limit
    ]


def routes(access):

    router = APIRouter(prefix="/knowledge")

    @router.get("/summary")
    def summary(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            row = db.execute(
                "select snapshot,updated,dirty or coalesce(next_expiry<=now(),false) from knowledge_consolidation where room=%s",
                (room,),
            ).fetchone()
            if not row:
                return {"entry_count": 0, "dirty": False}
            return {**row[0], "updated": row[1], "dirty": row[2]}

    @router.post("/{eid}/assessments")
    def assess(eid: UUID, body: Review, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            _, visibility, challenge = find_entry(db, room, actor, eid)
            if visibility != "sandbox":
                raise HTTPException(403, "Publish the knowledge before mission review.")
            version = db.execute(
                "select max(version) from knowledge_versions where room=%s and entry=%s",
                (room, eid),
            ).fetchone()[0]
            if version != body.version:
                raise HTTPException(409, "Review the current knowledge version.")
            if body.decision == "resolve" and not challenge:
                raise HTTPException(422, "Resolution requires a recorded challenge.")
            db.execute(
                """insert into knowledge_assessments(room,entry,version,actor,decision,reason)
                   values(%s,%s,%s,%s,%s,%s)""",
                (room, eid, body.version, actor, body.decision, body.reason),
            )
            dirty(db, room)
            return {"id": eid, "version": body.version, "decision": body.decision}

    @router.get("/{eid}/assessments")
    def assessments(eid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            find_entry(db, room, actor, eid)
            return [
                {
                    "version": version,
                    "actor": reviewer,
                    "decision": decision,
                    "reason": reason,
                    "created": created,
                }
                for version, reviewer, decision, reason, created in db.execute(
                    """select version,actor,decision,reason,created from knowledge_assessments
                    where room=%s and entry=%s order by sequence desc limit 100""",
                    (room, eid),
                )
            ]

    @router.put("/{eid}/vectors/{version}")
    def vectorize(eid: UUID, version: int, body: Vector, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.publish")
            owner, _, _ = find_entry(db, room, actor, eid)
            if owner != actor:
                raise HTTPException(403)
            if not db.execute(
                "select 1 from knowledge_versions where room=%s and entry=%s and version=%s",
                (room, eid, version),
            ).fetchone():
                raise HTTPException(404)
            db.execute(
                """insert into knowledge_vectors values(%s,%s,%s,%s,%s)
                on conflict(room,entry,version,model) do update set coordinates=excluded.coordinates""",
                (room, eid, version, body.model, normalize(body.values)),
            )
            return {"id": eid, "version": version, "model": body.model}

    @router.post("/similar")
    def similar(
        body: Vector,
        authorization: str = Header(),
        limit: int = Query(default=10, ge=1, le=30),
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            permitted(db, room, actor, "knowledge.read")
            return find_similar(db, room, actor, body, limit)

    return router
