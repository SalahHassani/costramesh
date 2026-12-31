"""Small fixed-membership topics. The server stores ciphertext and routing metadata."""

from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from security.access_control import protected

SCHEMA = """
create table if not exists circles(
 room bigint references rooms on delete cascade,id text,owner text not null,
 topic text not null,members text[] not null,expires timestamptz not null,
 primary key(room,id));
create table if not exists envelopes(
 room bigint,circle text,cursor bigserial,sender text not null,nonce text not null,
 ciphertext text not null,created timestamptz default now(),
 primary key(room,circle,cursor),unique(room,circle,nonce),
 foreign key(room,circle) references circles on delete cascade);
create or replace function retire_circles() returns trigger language plpgsql as $$
begin
 delete from circles where room=old.room and old.name=any(members);
 return old;
end $$;
drop trigger if exists member_departure on member_keys;
create trigger member_departure after delete or update of digest on member_keys
 for each row execute function retire_circles();
"""


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(max_length=60, pattern=r"\S")
    members: list[str] = Field(min_length=1, max_length=15)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{24}$")
    ciphertext: str = Field(
        pattern=r"^(?:[a-f0-9]{2})+$", min_length=34, max_length=8224
    )


def check(db, room, name, cid):
    protected(db, room)
    row = db.execute(
        """select owner from circles where room=%s and id=%s
        and %s=any(members) and expires>clock_timestamp()""",
        (room, cid, name),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row[0]


def routes(access):
    router = APIRouter(prefix="/studio/circles")

    @router.get("")
    def listing(authorization: str = Header()):
        with access(authorization, "studio.read") as (db, room, name):
            protected(db, room)
            rows = db.execute(
                """select id,owner,topic,members,expires from circles
            where room=%s and %s=any(members) and expires>now() order by topic,id""",
                (room, name),
            )
            return [
                {"id": i, "owner": o, "topic": t, "members": m, "expires": e}
                for i, o, t, m, e in rows
            ]

    @router.post("")
    def create(body: Topic, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, name):
            protected(db, room)
            names = sorted({name, *body.members})
            n, expires = db.execute(
                """select count(*),least(min(k.expires),now()+interval '7 days') from member_keys k join assignments a using(room,name)
            where k.room=%s and k.name=any(%s) and k.expires>now() and a.role<>'observer'""",
                (room, names),
            ).fetchone()
            if n != len(names) or n < 2:
                raise HTTPException(422, "Choose active worker or coordinator names.")
            cid = uuid4().hex
            db.execute(
                "insert into circles values(%s,%s,%s,%s,%s,%s)",
                (room, cid, name, body.topic, names, expires),
            )
            return {"id": cid}

    @router.delete("/{cid}")
    def retire(cid: str, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, name):
            if check(db, room, name, cid) != name:
                raise HTTPException(403)
            db.execute("delete from circles where room=%s and id=%s", (room, cid))
            return {"retired": True}

    @router.post("/{cid}")
    def send(cid: str, body: Envelope, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, name):
            check(db, room, name, cid)
            row = db.execute(
                """select cursor,sender,ciphertext from envelopes
            where room=%s and circle=%s and nonce=%s""",
                (room, cid, body.nonce),
            ).fetchone()
            if row:
                if row[1:] != (name, body.ciphertext):
                    raise HTTPException(409, "Nonce already used.")
                return {"cursor": row[0]}
            cursor = db.execute(
                """insert into envelopes(room,circle,sender,nonce,ciphertext)
            values(%s,%s,%s,%s,%s) returning cursor""",
                (room, cid, name, body.nonce, body.ciphertext),
            ).fetchone()
            return {"cursor": cursor[0]}

    @router.get("/{cid}")
    def read(
        cid: str,
        after: int = Query(default=0, ge=0, lt=2**63),
        authorization: str = Header(),
    ):
        with access(authorization, "studio.read") as (db, room, name):
            check(db, room, name, cid)
            rows = db.execute(
                """select cursor,sender,nonce,ciphertext,created from envelopes
            where room=%s and circle=%s and cursor>%s order by cursor limit 100""",
                (room, cid, after),
            )
            return [
                {"cursor": i, "sender": s, "nonce": n, "ciphertext": c, "at": t}
                for i, s, n, c, t in rows
            ]

    return router
