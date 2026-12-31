"""Small, immutable room attachments. File names never become filesystem paths."""

from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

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


def routes(access):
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
                raise HTTPException(
                    409, "This file changed. Check its latest version first."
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
                raise HTTPException(404)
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
