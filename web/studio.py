"""Opt-in collaboration tools restricted to active protected room members."""

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from efficiency import Options, compare, evaluate
from security.access_control import protected

SCHEMA = """
update assignments a set powers=a.powers || array['studio.read','studio.write'] from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('studio.write'=any(a.powers));
create table if not exists profiles(
 room bigint, name text, description text not null, skills text[] not null,
 primary key(room,name),foreign key(room,name) references member_keys on delete cascade);
"""


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(max_length=180, pattern=r"\S")
    skills: list[str] = Field(min_length=1, max_length=12)
    consent: bool = Field(strict=True)


def routes(access):
    router = APIRouter()

    @router.get("/studio/profiles")
    def directory(
        authorization: str = Header(), q: str = Query(default="", max_length=64)
    ):
        with access(authorization, "studio.read") as (db, room, name):
            protected(db, room)
            rows = db.execute(
                """select p.name,p.description,p.skills from profiles p
                join member_keys k using(room,name) where p.room=%s and k.expires>now()
                and strpos(lower(p.name||' '||array_to_string(p.skills,' ')),lower(%s))>0
                order by p.name limit 100""",
                (room, q),
            )
            return [
                {"name": n, "description": d, "skills": s, "mine": n == name}
                for n, d, s in rows
            ]

    @router.put("/studio/profiles")
    def publish(body: Profile, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, name):
            protected(db, room)
            skills = sorted({s.strip().lower() for s in body.skills})
            if not body.consent or not all(
                0 < len(s) <= 64 and s.isprintable() for s in skills
            ):
                raise HTTPException(422, "Confirm sharing and check each skill.")
            db.execute(
                """insert into profiles values(%s,%s,%s,%s)
            on conflict(room,name) do update set description=excluded.description,skills=excluded.skills""",
                (room, name, body.description, skills),
            )
            return {"name": name, "skills": skills}

    @router.delete("/studio/profiles")
    def unpublish(authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, name):
            protected(db, room)
            db.execute("delete from profiles where room=%s and name=%s", (room, name))
            return {"removed": True}

    @router.post("/studio/evaluate")
    def benchmark(
        options: Options, authorization: str = Header(), all_routes: bool = False
    ):
        with access(authorization, "studio.write") as (db, room, _):
            protected(db, room)
            return compare(options) if all_routes else [evaluate(options)]

    return router
