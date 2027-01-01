"""Small, immutable room attachments. File names never become filesystem paths."""

import re
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from knowledge import reading
from security import grants, leaks

LIMIT = 5 * 1024 * 1024
SCHEMA = """
create table if not exists files(
 room bigint references rooms on delete cascade, id text, name text,
 primary key(room,id), unique(room,name));
create table if not exists versions(
 room bigint, id text, version int, author text, content bytea not null,
 created timestamptz default now(), primary key(room,id,version),
 foreign key(room,id) references files on delete cascade);
"""

# The text of one version is worked out once and has the same access as the file.
TEXT = """
create table if not exists file_text(
 room bigint, id text, version int, status text not null, note text not null,
 content text not null, primary key(room,id,version),
 foreign key(room,id,version) references versions on delete cascade);
"""
PAGE = 60_000  # characters in one answer


def listing(db, room, actor):
    permissions = grants.rights(db, room, actor)
    rows = db.execute(
        """select id,name,version,author,created,octet_length(content)
 from files join versions using(room,id) where room=%s order by name,version desc""",
        (room,),
    )
    return [
        {
            **permissions[i],
            "id": i,
            "name": n,
            "version": v,
            "author": a,
            "created": c,
            "size": size,
        }
        for i, n, v, a, c, size in rows
    ]


def simple_name(filename):
    if (
        not filename.strip()
        or len(filename) > 150
        or filename in (".", "..")
        or not filename.isprintable()
        or "/" in filename
        or "\\" in filename
    ):
        raise HTTPException(400, "Choose a simple file name up to 150 characters.")
    return filename


def reserve(db, room, size):
    count, used = db.execute(
        "select count(*),coalesce(sum(octet_length(content)),0) from versions where room=%s",
        (room,),
    ).fetchone()
    if count >= 500 or used + size > 50 * 1024 * 1024:
        raise HTTPException(413, "Room storage limit reached.")


def append(db, room, author, filename, data):
    """Add an agent's file. An agent never adds versions to someone else's file."""
    row = db.execute(
        """select f.id,max(v.version),bool_and(v.author=%s) and not f.restricted
        from files f join versions v using(room,id) where f.room=%s and f.name=%s
        group by f.id,f.restricted""",
        (author, room, filename),
    ).fetchone()
    if row and not row[2]:
        raise HTTPException(409, "That file name belongs to someone else.")
    reserve(db, room, len(data))
    fid, version = (row[0], row[1] + 1) if row else (uuid4().hex, 1)
    if not row:
        db.execute(
            "insert into files(room,id,name,restricted) values(%s,%s,%s,false)",
            (room, fid, filename),
        )
    db.execute(
        "insert into versions(room,id,version,author,content) values(%s,%s,%s,%s,%s)",
        (room, fid, version, author, data),
    )
    return {"id": fid, "name": filename, "version": version}


def readable(db, room, actor, fid):
    item = grants.rights(db, room, actor).get(fid)
    if item and not item["readable"]:
        raise HTTPException(403, "File access requires approval.")


def text_of(access, connect, authorization, fid, version):
    """The text of one version, read outside a transaction because it takes time."""
    with access(authorization, "resource.read") as (db, room, actor):
        readable(db, room, actor, fid)
        row = db.execute(
            """select f.name,v.content,t.status,t.note,t.content from files f
            join versions v using(room,id)
            left join file_text t using(room,id,version)
            where f.room=%s and f.id=%s and v.version=%s""",
            (room, fid, version),
        ).fetchone()
    if not row:
        raise HTTPException(404, "The file has no such version.")
    name, data, status, note, text = row
    if status:
        return {"name": name, "status": status, "note": note, "text": text}
    found = reading.read(name, bytes(data))
    if found["status"] != "busy":
        # Reading a file is allowed with a read-only snapshot, which keeps nothing.
        with connect() as db:
            db.execute(
                """insert into file_text(room,id,version,status,note,content)
                select room,id,version,%s,%s,%s from versions
                where room=%s and id=%s and version=%s on conflict do nothing""",
                (found["status"], found["note"], found["text"], room, fid, version),
            )
    return {"name": name, **found}


# Where a part of the text starts: a page, lines, a cell, paragraphs or a heading.
MARK = re.compile(r"(?m)^(?:\[(?:page|lines|cell|paragraph) [^\]\n]*\]|#{1,6} .*)$")


def section(text, part):
    """One part by its mark ("page 3", "cell 2") or the words of its heading."""
    wanted = part.strip().casefold()
    marks = list(MARK.finditer(text))
    for place, mark in enumerate(marks):
        label = mark.group().strip("[]# ").casefold()
        if label == wanted or label.startswith(wanted + ","):
            # A heading holds its paragraphs, up to the next heading.
            rest = marks[place + 1 :]
            if mark.group().startswith("#"):
                rest = [m for m in rest if m.group().startswith("#")]
            return text[mark.start() : rest[0].start() if rest else len(text)]
    return ""


def routes(access, connect):
    router = APIRouter()

    @router.get("/files")
    def files(authorization: str = Header()):
        with access(authorization, "resource.list") as (db, room, _name):
            return listing(db, room, _name)

    def confirm(authorization, action):
        """Refuse before the body is read. The change checks again."""
        with access(authorization, action):
            pass

    def save(authorization, filename, base, data, restricted):
        with access(authorization, "resource.write" if base else "resource.share") as (
            db,
            room,
            actor,
        ):
            leaks.guard(db, room, filename)
            row = db.execute(
                """select id,max(version) from files join versions using(room,id)
    where room=%s and name=%s group by id""",
                (room, filename),
            ).fetchone()
            if row and not grants.rights(db, room, actor)[row[0]]["writable"]:
                raise HTTPException(403, "File access requires approval.")
            if restricted and (
                row
                or not db.execute(
                    "select 1 from rooms where id=%s and security='key'", (room,)
                ).fetchone()
            ):
                raise HTTPException(
                    400, "Only new protected-room files may be restricted."
                )
            if (row[1] if row else 0) != base:
                newest = row[1] if row else 0
                raise HTTPException(
                    409,
                    f"The newest version of this file is {newest}, not {base}. Read it, "
                    f"then send yours with base {newest}."
                    if newest
                    else "There is no such file yet. Send it with base 0.",
                )
            reserve(db, room, len(data))
            fid = row[0] if row else uuid4().hex
            if not row:
                db.execute(
                    "insert into files(room,id,name,restricted) values(%s,%s,%s,%s)",
                    (room, fid, filename, restricted),
                )
            db.execute(
                "insert into versions(room,id,version,author,content) values(%s,%s,%s,%s,%s)",
                (room, fid, base + 1, actor, data),
            )
            return {"id": fid, "name": filename, "version": base + 1}

    @router.post("/files")
    async def upload(
        request: Request,
        authorization: str = Header(),
        x_filename: str = Header(max_length=1800),
        x_restricted: bool = Header(default=False),
        x_base: int = Header(default=0, ge=0),
    ):
        filename = simple_name(unquote(x_filename))
        await run_in_threadpool(
            confirm, authorization, "resource.write" if x_base else "resource.share"
        )
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > LIMIT:
                raise HTTPException(413, "Maximum upload is 5 MiB.")
            data.extend(part)
        return await run_in_threadpool(
            save, authorization, filename, x_base, bytes(data), x_restricted
        )

    @router.get("/files/{fid}/{version}/text")
    def text(
        fid: str,
        version: int,
        start: int = Query(default=0, ge=0),
        part: str = Query(default="", max_length=200),
        authorization: str = Header(),
    ):
        found = text_of(access, connect, authorization, fid, version)
        if part and found["status"] == "ok":
            found["text"] = section(found["text"], part)
            if not found["text"]:
                raise HTTPException(404, "The file has no such part.")
        size = len(found["text"])
        found["text"] = found["text"][start : start + PAGE]
        following = start + PAGE
        return {**found, "next": following if following < size else None}

    @router.get("/files/{fid}/{version}")
    def download(fid: str, version: int, authorization: str = Header()):
        with access(authorization, "resource.read") as (db, room, _name):
            item = grants.rights(db, room, _name).get(fid)
            if item and not item["readable"]:
                raise HTTPException(403, "File access requires approval.")
            row = db.execute(
                "select content from versions where room=%s and id=%s and version=%s",
                (room, fid, version),
            ).fetchone()
            if not row:
                raise HTTPException(404, "The file has no such version.")
            return Response(
                row[0],
                media_type="application/octet-stream",
                headers={
                    "Content-Disposition": "attachment",
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                },
            )

    return router
