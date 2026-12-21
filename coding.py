"""Protected task claims and immutable proposals for the room's notice fixture."""

import subprocess
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from git_fixture import FILES, SCOPES, analyze, build, overlaps

SCHEMA = """
update assignments a set powers=a.powers || array['code.read','code.write'] from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('code.write'=any(a.powers));
update assignments a set powers=array_append(a.powers,'code.review') from rooms r
 where a.room=r.id and r.security='key' and a.role='coordinator' and not ('code.review'=any(a.powers));
create table if not exists code_projects(
 room bigint primary key references rooms on delete cascade, revision integer not null default 0,
 files jsonb not null);
create table if not exists code_leases(
 room bigint, task text, actor text not null, lease text not null, scope text not null,
 started integer not null, candidate text, expires timestamptz not null,
 primary key(room,task), foreign key(room,task) references tasks on delete cascade,
 foreign key(room,actor) references member_keys on delete cascade);
create table if not exists code_changes(
 room bigint, id text, task text not null, actor text not null, lease text not null,
 path text not null, proposal jsonb not null, applied integer, reviewer text,
 created timestamptz default now(), merged timestamptz,
 primary key(room,id),unique(room,applied),
 foreign key(room,task) references tasks on delete cascade);
"""


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(pattern=r"^[a-f0-9]{32}$")


class Claim(Input):
    scope: str = Field(max_length=100)
    revision: int = Field(ge=1)


class Lease(Input):
    lease: str = Field(pattern=r"^[a-f0-9]{32}$")


class Stage(Lease):
    path: str = Field(max_length=100)
    text: str = Field(max_length=8192)
    head: int = Field(ge=0)
    previous: str | None
    reconcile: bool = False


class Review(Lease):
    candidate: str = Field(pattern=r"^[a-f0-9]{32}$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    head: int = Field(ge=0)


def protected(db, room):
    if not db.execute(
        "select 1 from rooms where id=%s and security='key'", (room,)
    ).fetchone():
        raise HTTPException(403, "Use a protected room for coding work.")


def project(db, room):
    return db.execute(
        "select revision,files from code_projects where room=%s", (room,)
    ).fetchone() or (0, FILES)


def task_body(db, room, task):
    row = db.execute(
        "select body from tasks where room=%s and id=%s", (room, task)
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row[0]


def live(db, room):
    rows = db.execute(
        """select l.task,l.actor,l.lease,l.scope,l.started,l.candidate,l.expires from code_leases l
        join member_keys k on k.room=l.room and k.name=l.actor
        where l.room=%s and least(l.expires,k.expires)>clock_timestamp() order by l.task""",
        (room,),
    )
    return {
        t: {
            "task": t,
            "actor": a,
            "lease": lid,
            "scope": s,
            "started": base,
            "candidate": c,
            "expires": e,
        }
        for t, a, lid, s, base, c, e in rows
    }


def validate(db, room, name, body, review=False):
    protected(db, room)
    task = task_body(db, room, body.task)
    claim = live(db, room).get(body.task)
    if not claim or claim["lease"] != body.lease or claim["actor"] != task["assignee"]:
        raise HTTPException(409, "Claim expired or changed.")
    if review:
        if task["owner"] != name or task["status"] not in ("active", "review"):
            raise HTTPException(403, "Review requires the human task creator.")
    elif task["assignee"] != name or task["status"] != "active":
        raise HTTPException(403, "Only the active assignee can edit.")
    return claim


def changed(db, room, path, since):
    return bool(
        db.execute(
            "select 1 from code_changes where room=%s and path=%s and applied>%s",
            (room, path, since),
        ).fetchone()
    )


def check_stage(db, room, name, body):
    claim = validate(db, room, name, body)
    head, files = project(db, room)
    if body.path not in FILES or not overlaps(claim["scope"], body.path):
        raise HTTPException(422, "Select a file within the claim.")
    if head != body.head or body.previous != claim["candidate"]:
        raise HTTPException(409, "Refresh to see the current base and proposal.")
    if changed(db, room, body.path, claim["started"]) and not body.reconcile:
        raise HTTPException(
            409, "File changed. Reconcile against the current text before restaging."
        )
    return files


def routes(access):
    router = APIRouter()

    @router.get("/coding")
    def snapshot(authorization: str = Header()):
        with access(authorization, "code.read") as (db, room, _name):
            protected(db, room)
            head, files = project(db, room)
            claims = live(db, room)
            dependencies = analyze(files)
            for c in claims.values():
                c["overlaps"] = [
                    other["actor"]
                    for other in claims.values()
                    if other != c and overlaps(c["scope"], other["scope"])
                ]
                c["changed"] = [
                    p
                    for p in FILES
                    if overlaps(c["scope"], p) and changed(db, room, p, c["started"])
                ]
            rows = db.execute(
                """select id,task,actor,path,applied,reviewer,merged,merged>now()-interval '15 minutes'
              from code_changes where room=%s order by created desc,id limit 50""",
                (room,),
            )
            history = [
                {
                    "id": i,
                    "task": t,
                    "actor": a,
                    "path": p,
                    "applied": n,
                    "reviewer": r,
                    "merged": m,
                    "recent": bool(recent),
                }
                for i, t, a, p, n, r, m, recent in rows
            ]
            return {
                "head": head,
                "files": files,
                "scopes": SCOPES,
                "claims": list(claims.values()),
                "dependencies": dependencies,
                "history": history,
            }

    @router.post("/coding/claim")
    def claim(body: Claim, authorization: str = Header()):
        with access(authorization, "code.write") as (db, room, name):
            protected(db, room)
            task = task_body(db, room, body.task)
            if task["assignee"] != name or task["status"] != "active":
                raise HTTPException(403, "Claim an active task first.")
            if body.scope not in SCOPES:
                raise HTTPException(422, "Unknown file or module.")
            if task["revision"] != body.revision:
                raise HTTPException(409, "Task changed.")
            previous = live(db, room).get(body.task)
            if previous:
                if previous["scope"] != body.scope:
                    raise HTTPException(409, "Release the current claim first.")
                return previous
            db.execute(
                "insert into code_projects(room,files) values(%s,%s) on conflict do nothing",
                (room, Jsonb(FILES)),
            )
            db.execute(
                "delete from code_leases where room=%s and task=%s", (room, body.task)
            )
            db.execute(
                """insert into code_leases(room,task,actor,lease,scope,started,expires)
                select k.room,%s,k.name,%s,%s,p.revision,least(k.expires,now()+interval '30 minutes')
                from member_keys k join code_projects p using(room) where k.room=%s and k.name=%s""",
                (body.task, uuid4().hex, body.scope, room, name),
            )
            return live(db, room)[body.task]

    @router.post("/coding/release")
    def release(body: Lease, authorization: str = Header()):
        with access(authorization, "code.write") as (db, room, name):
            protected(db, room)
            if not db.execute(
                "delete from code_leases where room=%s and task=%s and lease=%s and actor=%s",
                (room, body.task, body.lease, name),
            ).rowcount:
                raise HTTPException(409, "Stale claim.")
            return {"released": True}

    @router.post("/coding/stage")
    def stage(body: Stage, authorization: str = Header()):
        with access(authorization, "code.read") as (db, room, name):
            files = check_stage(db, room, name, body)
        try:
            proposal = build(files, body.path, body.text, body.lease)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(503, "Local Git worktree unavailable.") from exc
        with access(authorization, "code.write") as (db, room, name):
            check_stage(db, room, name, body)
            cid = uuid4().hex
            proposal.update(
                original=files[body.path],
                text=body.text,
                head=body.head,
                reconciled=body.reconcile,
            )
            db.execute(
                """insert into code_changes(room,id,task,actor,lease,path,proposal)
                values(%s,%s,%s,%s,%s,%s,%s)""",
                (room, cid, body.task, name, body.lease, body.path, Jsonb(proposal)),
            )
            db.execute(
                "update code_leases set candidate=%s where room=%s and task=%s",
                (cid, room, body.task),
            )
            return {"id": cid, **proposal}

    @router.get("/coding/changes/{cid}")
    def detail(cid: str, authorization: str = Header()):
        with access(authorization, "code.read") as (db, room, _name):
            protected(db, room)
            row = db.execute(
                "select task,actor,path,proposal,applied,reviewer from code_changes where room=%s and id=%s",
                (room, cid),
            ).fetchone()
            if not row:
                raise HTTPException(404)
            t, a, p, data, n, r = row
            head, files = project(db, room)
            return {
                **data,
                "id": cid,
                "task": t,
                "actor": a,
                "path": p,
                "applied": n,
                "reviewer": r,
                "current": files[p],
                "current_head": head,
                "conflict": changed(db, room, p, data["head"]),
                "checks": analyze({**files, p: data["text"]}),
            }

    @router.post("/coding/apply")
    def apply(body: Review, authorization: str = Header()):
        with access(authorization, "code.review") as (db, room, name):
            claim = validate(db, room, name, body, review=True)
            head, files = project(db, room)
            if head != body.head or claim["candidate"] != body.candidate:
                raise HTTPException(409, "Review is stale. Reload the diff.")
            path, data = db.execute(
                "select path,proposal from code_changes where room=%s and id=%s and lease=%s",
                (room, body.candidate, body.lease),
            ).fetchone()
            if data["digest"] != body.digest or changed(db, room, path, data["head"]):
                raise HTTPException(
                    409, "File or patch changed. Reconcile before approval."
                )
            merged = {**files, path: data["text"]}
            if any(d["missing"] for d in analyze(merged)):
                raise HTTPException(
                    409, "An imported definition is missing. Revise the proposal."
                )
            db.execute(
                "update code_projects set files=%s,revision=revision+1 where room=%s",
                (Jsonb(merged), room),
            )
            db.execute(
                "update code_changes set applied=%s,reviewer=%s,merged=now() where room=%s and id=%s",
                (head + 1, name, room, body.candidate),
            )
            db.execute(
                "delete from code_leases where room=%s and task=%s", (room, body.task)
            )
            return {"head": head + 1, "applied": body.candidate}

    return router
