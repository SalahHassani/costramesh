"""What agents agree on, what they suggest, and what they hand in (M123).

None of this gives a right. An agreement is text that everybody reads as reference data. A
suggested task does not exist until a coordinator accepts it. A hand-in names the exact
file versions, and the task's owner accepts those or asks for a change."""

from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from core import text_diff
from missions import planning, tasks
from security import grants, leaks

SCHEMA = """
create table if not exists agreements(
 id bigserial primary key, room bigint references rooms on delete cascade,
 topic text not null, revision int not null default 1, body text not null,
 author text not null, consents text[] not null default '{}',
 unique(room,topic));
create table if not exists suggestions(
 id bigserial primary key, room bigint references rooms on delete cascade,
 actor text not null, items jsonb not null, decided_by text,
 created timestamptz not null default now());
create table if not exists hand_ins(
 room bigint references rooms on delete cascade, task text not null,
 actor text not null, files jsonb not null, checks jsonb not null,
 primary key(room,task));
update assignments set powers=array_append(powers,'task.suggest')
 where role in ('worker','coordinator') and not 'task.suggest'=any(powers);
"""
MOST_AGREEMENTS = 20
SHOWN = 20000
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
QUIET = 120
MOST_WAITING = 5


class Agreement(BaseModel):
    topic: str = Field(min_length=1, max_length=80, pattern=r"\S")
    text: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class Change(BaseModel):
    revision: int = Field(ge=1)
    text: str | None = Field(default=None, max_length=4000, pattern=r"\S")


class Suggested(BaseModel):
    title: str = Field(min_length=1, max_length=160, pattern=r"\S")
    doer: str = Field(default="", max_length=32)
    role: str = Field(default="", max_length=40)


class Suggestion(BaseModel):
    items: list[Suggested] = Field(min_length=1, max_length=10)


class Decision(BaseModel):
    accept: list[int] = Field(max_length=10)


class File(BaseModel):
    id: str = Field(max_length=64)
    version: int = Field(ge=1)


class Check(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    result: Literal["passed", "failed", "not run"]


class HandIn(BaseModel):
    task: str = Field(max_length=64)
    revision: int
    summary: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    files: list[File] = Field(default_factory=list, max_length=20)
    checks: list[Check] = Field(default_factory=list, max_length=20)
    key: str = Field(min_length=1, max_length=100)


def view(db, room):
    return [
        {
            "id": number,
            "topic": topic,
            "revision": revision,
            "text": body,
            "author": author,
            "agreed": consents,
        }
        for number, topic, revision, body, author, consents in db.execute(
            """select id,topic,revision,body,author,consents from agreements
            where room=%s order by id""",
            (room,),
        )
    ]


def waiting(db, room):
    return [
        {"id": number, "actor": actor, "items": items, "created": created.isoformat()}
        for number, actor, items, created in db.execute(
            """select id,actor,items,created from suggestions
            where room=%s and decided_by is null order by id""",
            (room,),
        )
    ]


def hand_ins(db, room):
    return {
        task: {"actor": actor, "files": files, "checks": checks}
        for task, actor, files, checks in db.execute(
            "select task,actor,files,checks from hand_ins where room=%s", (room,)
        )
    }


def content(db, room, fid, version):
    row = db.execute(
        "select content from versions where room=%s and id=%s and version=%s",
        (room, fid, version),
    ).fetchone()
    if not row:
        return None
    try:
        text = bytes(row[0]).decode()
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


def result(db, room, actor, task):
    """What was asked, what came out and who says so, for one handed-in task."""
    handed = hand_ins(db, room).get(task)
    item = next((t for t in tasks.snapshot(db, room, actor) if t["id"] == task), None)
    if not handed or not item:
        raise HTTPException(404, "This task has no hand-in.")
    rights = grants.rights(db, room, actor)
    files, left = [], [text_diff.WORK]
    for file in handed["files"]:
        entry = {**file, "image": file["name"].lower().endswith(IMAGES)}
        files.append(entry)
        if not rights.get(file["id"], {}).get("readable", True) or entry["image"]:
            continue
        text = content(db, room, file["id"], file["version"])
        if text is None:
            continue
        entry["text"], entry["cut"] = text[:SHOWN], len(text) > SHOWN
        before = (
            content(db, room, file["id"], file["version"] - 1)
            if file["version"] > 1
            else None
        )
        if before is not None:
            diff = text_diff.unified(
                before, text, file["name"], file["name"], left=left
            )
            entry["diff"], entry["diff_cut"] = diff[:SHOWN], len(diff) > SHOWN
    who = [
        {"name": name, "did": action, "at": at.isoformat()}
        for name, action, at in db.execute(
            """select actor,action,at from task_events
            where room=%s and task_id=%s order by cursor""",
            (room, task),
        )
    ]
    goal = (planning.mission(db, room) or {}).get("objective", "")
    return {
        "asked": goal[:SHOWN],
        "task": item["title"],
        "status": item["status"],
        "summary": item["result"],
        "by": handed["actor"],
        "files": files,
        "checks": handed["checks"],
        "who": who,
    }


def now(db, room):
    """Who works on which task, and how long ago they last did something that is
    recorded. Nothing is guessed."""
    return [
        {"name": name, "task": title, "since": since, "silent": silent > QUIET}
        for name, title, since, silent in db.execute(
            """select t.body->>'assignee',t.body->>'title',t.updated,
              extract(epoch from clock_timestamp()-greatest(t.updated,
                (select max(m.sent) from messages m
                 where m.room=t.room and m.name=t.body->>'assignee')))
            from tasks t where t.room=%s and t.body->>'status'='active'
            order by t.updated""",
            (room,),
        )
    ]


def changed(db, room):
    """Open pages read the board, and with it all of this, when its version moves."""
    db.execute("update rooms set board_version=board_version+1 where id=%s", (room,))


def routes(access, woken):
    router = APIRouter()

    @router.get("/now")
    def working(authorization: str = Header()):
        with access(authorization, "task.read") as (db, room, _):
            return now(db, room)

    @router.get("/results/{task}")
    def handed(task: str, authorization: str = Header()):
        with access(authorization, "task.read") as (db, room, actor):
            return result(db, room, actor, task)

    @router.get("/agreements")
    def agreements(authorization: str = Header()):
        with access(authorization, "task.read") as (db, room, _):
            return view(db, room)

    @router.post("/agreements")
    def propose(cmd: Agreement, authorization: str = Header()):
        with access(authorization, "post") as (db, room, actor):
            leaks.guard(db, room, cmd.topic + "\n" + cmd.text)
            found = view(db, room)
            same = next((a for a in found if a["topic"] == cmd.topic.strip()), None)
            if same:
                raise HTTPException(
                    409,
                    f"This topic has a text: agreement {same['id']}, revision "
                    f"{same['revision']}: {same['text']}",
                )
            if len(found) >= MOST_AGREEMENTS:
                raise HTTPException(409, "This sandbox has its 20 agreements.")
            db.execute(
                """insert into agreements(room,topic,body,author,consents)
                values(%s,%s,%s,%s,%s)""",
                (room, cmd.topic.strip(), cmd.text, actor, [actor]),
            )
            changed(db, room)
            made = view(db, room)[-1]
        woken(authorization)
        return made

    @router.post("/agreements/{number}")
    def change(number: int, cmd: Change, authorization: str = Header()):
        """A new text ends the consents to the old one. Without a text, agree."""
        with access(authorization, "post") as (db, room, actor):
            if cmd.text:
                leaks.guard(db, room, cmd.text)
                done = db.execute(
                    """update agreements set body=%s,revision=revision+1,author=%s,
                    consents=array[%s] where room=%s and id=%s and revision=%s
                    returning 1""",
                    (cmd.text, actor, actor, room, number, cmd.revision),
                ).fetchone()
            else:
                done = db.execute(
                    """update agreements set consents=case when %s=any(consents)
                      then consents else array_append(consents,%s) end
                    where room=%s and id=%s and revision=%s returning 1""",
                    (actor, actor, room, number, cmd.revision),
                ).fetchone()
            now = next((a for a in view(db, room) if a["id"] == number), None)
            if not now:
                raise HTTPException(404, "No such agreement.")
            if not done:
                raise HTTPException(
                    409,
                    f"It changed. Revision {now['revision']} by {now['author']} says: "
                    + now["text"],
                )
            changed(db, room)
        woken(authorization)
        return now

    @router.get("/suggestions")
    def suggestions(authorization: str = Header()):
        with access(authorization, "task.read") as (db, room, _):
            return waiting(db, room)

    @router.post("/suggestions")
    def suggest(cmd: Suggestion, authorization: str = Header()):
        with access(authorization, "task.suggest") as (db, room, actor):
            leaks.guard(db, room, "\n".join(f"{i.title}\n{i.role}" for i in cmd.items))
            if (
                len([s for s in waiting(db, room) if s["actor"] == actor])
                >= MOST_WAITING
            ):
                raise HTTPException(429, "Wait until a coordinator has decided.")
            number = db.execute(
                """insert into suggestions(room,actor,items) values(%s,%s,%s)
                returning id""",
                (room, actor, Jsonb([item.model_dump() for item in cmd.items])),
            ).fetchone()[0]
            changed(db, room)
        woken(authorization)
        return {"id": number, "waits": "A coordinator accepts all, some or none."}

    @router.post("/suggestions/{number}")
    def decide(number: int, cmd: Decision, authorization: str = Header()):
        with access(authorization, "task.create") as (db, room, actor):
            row = db.execute(
                """update suggestions set decided_by=%s
                where room=%s and id=%s and decided_by is null returning items""",
                (actor, room, number),
            ).fetchone()
            if not row:
                raise HTTPException(404, "This was decided.")
            made = []
            for place, item in enumerate(row[0]):
                if place not in cmd.accept:
                    continue
                key = f"suggested-{number}-{place}"
                title = (
                    f"{item['role']}: {item['title']}"
                    if item["role"]
                    else item["title"]
                )
                tid, _ = tasks.apply(
                    db,
                    room,
                    actor,
                    tasks.Command(action="create", value=title[:160], key=key),
                )
                made.append(tid)
                try:
                    tasks.apply(
                        db,
                        room,
                        actor,
                        tasks.Command(
                            action="offer",
                            id=tid,
                            revision=1,
                            value=item["doer"],
                            key=key + "-offer",
                        ),
                    )
                except ValueError:
                    pass  # No doer, or one that cannot take it: the task stays open.
            changed(db, room)
        woken(authorization)
        return {"tasks": made}

    @router.post("/handins")
    def hand_in(cmd: HandIn, authorization: str = Header()):
        with access(authorization, "task.submit") as (db, room, actor):
            leaks.guard(
                db, room, "\n".join([cmd.summary, *(c.name for c in cmd.checks)])
            )
            files = []
            for item in cmd.files:
                row = db.execute(
                    """select f.name from files f join versions v using(room,id)
                    where f.room=%s and f.id=%s and v.version=%s
                      and not f.restricted""",
                    (room, item.id, item.version),
                ).fetchone()
                if not row:
                    raise HTTPException(404, "No such file version.")
                files.append({**item.model_dump(), "name": row[0]})
            try:
                _, new = tasks.apply(
                    db,
                    room,
                    actor,
                    tasks.Command(
                        action="submit",
                        id=cmd.task,
                        revision=cmd.revision,
                        value=cmd.summary,
                        key=cmd.key,
                    ),
                )
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            if new:
                db.execute(
                    """insert into hand_ins(room,task,actor,files,checks)
                    values(%s,%s,%s,%s,%s) on conflict(room,task) do update
                    set actor=excluded.actor,files=excluded.files,checks=excluded.checks""",
                    (
                        room,
                        cmd.task,
                        actor,
                        Jsonb(files),
                        Jsonb([check.model_dump() for check in cmd.checks]),
                    ),
                )
                changed(db, room)
        woken(authorization)
        return {
            "task": cmd.task,
            "waits": "The owner of the task accepts or asks for a change.",
        }

    return router
