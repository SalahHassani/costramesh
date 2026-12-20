"""Small, immutable room attachments. File names never become filesystem paths."""

from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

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


def listing(db, room):
    rows = db.execute(
        """select id,name,version,author,created,octet_length(content)
 from files join versions using(room,id) where room=%s order by name,version desc""",
        (room,),
    )
    return [
        {"id": i, "name": n, "version": v, "author": a, "created": c, "size": size}
        for i, n, v, a, c, size in rows
    ]


def routes(access):
    router = APIRouter()

    @router.get("/files")
    def files(authorization: str = Header()):
        with access(authorization, "resource.list") as (db, room, _name):
            return listing(db, room)

    def save(authorization, filename, base, data):
        with access(authorization, "resource.write" if base else "resource.share") as (
            db,
            room,
            actor,
        ):
            row = db.execute(
                """select id,max(version) from files join versions using(room,id)
    where room=%s and name=%s group by id""",
                (room, filename),
            ).fetchone()
            if (row[1] if row else 0) != base:
                raise HTTPException(
                    409, "This file changed. Check its latest version first."
                )
            count, size = db.execute(
                "select count(*),coalesce(sum(octet_length(content)),0) from versions where room=%s",
                (room,),
            ).fetchone()
            if count >= 500 or size + len(data) > 50 * 1024 * 1024:
                raise HTTPException(413, "Room storage limit reached.")
            fid = row[0] if row else uuid4().hex
            if not row:
                db.execute("insert into files values(%s,%s,%s)", (room, fid, filename))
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
        x_base: int = Header(default=0, ge=0),
    ):
        filename = unquote(x_filename)
        if (
            not filename.strip()
            or len(filename) > 150
            or filename in (".", "..")
            or not filename.isprintable()
            or "/" in filename
            or "\\" in filename
        ):
            raise HTTPException(400, "Choose a simple file name up to 150 characters.")
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > LIMIT:
                raise HTTPException(413, "Maximum upload is 5 MiB.")
            data.extend(part)
        return await run_in_threadpool(
            save, authorization, filename, x_base, bytes(data)
        )

    @router.get("/files/{fid}/{version}")
    def download(fid: str, version: int, authorization: str = Header()):
        with access(authorization, "resource.read") as (db, room, _name):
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
