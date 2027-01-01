"""Extensions (M124): one JSON file that adds roles, templates, commands and tool names.

A file holds no code and the server runs none of it. The owner sees what it adds and
confirms the exact SHA-256 of its text. A command only fills the message box. Tools come
only from addresses that the operator already configured, and arrive disabled, so a file
opens no new connection and grants nothing."""

import hashlib
import json

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agents import tool_runtime
from missions import templates
from security import leaks, passkeys, plugins

SCHEMA = """
create table if not exists extensions(
 room bigint references rooms on delete cascade, id text, sha text not null,
 body jsonb not null, installed_by text not null, primary key(room,id));
"""
MOST_BYTES, MOST_INSTALLED = 64 * 1024, 20


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Role(Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    title: str = Field(max_length=80, pattern=r"\S")
    instructions: str = Field(max_length=1500, pattern=r"\S")


class Template(templates.Template):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,23}$")


class Tools(Model):
    url: str = Field(max_length=300, pattern=r"^https?://[^\s@]+$")
    names: list[str] = Field(min_length=1, max_length=20)


class Command(Model):
    name: str = Field(pattern=r"^/[a-z][a-z0-9-]{0,31}$")
    text: str = Field(max_length=2000, pattern=r"\S")


class Extension(Model):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,23}$")
    version: str = Field(pattern=r"^\d{1,4}(\.\d{1,4}){0,2}$")
    title: str = Field(max_length=80, pattern=r"\S")
    author: str = Field(max_length=80, pattern=r"\S")
    roles: list[Role] = Field(default_factory=list, max_length=8)
    templates: list[Template] = Field(default_factory=list, max_length=5)
    tools: list[Tools] = Field(default_factory=list, max_length=5)
    commands: list[Command] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def once(self):
        for found, what in (
            ([c.name for c in self.commands], "command"),
            ([r.name for r in self.roles], "role"),
            ([t.key for t in self.templates], "template"),
        ):
            if len(found) != len(set(found)):
                raise ValueError(f"The same {what} is named twice.")
        return self


class Text(BaseModel):
    text: str = Field(max_length=MOST_BYTES)
    sha256: str = Field(default="", max_length=64)


def read(db, room, text):
    if len(text.encode()) > MOST_BYTES:
        raise HTTPException(413, "An extension is at most 64 KiB.")
    try:
        found = Extension.model_validate(json.loads(text))
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(map(str, first["loc"]))
        raise HTTPException(422, f"Not an extension: {where}: {first['msg']}") from None
    except (ValueError, RecursionError):
        raise HTTPException(422, "Not an extension: this is not JSON.") from None
    if leaks.find(db, room, text):
        raise HTTPException(422, "The file holds a key. Keys belong in the vault.")
    return found


def installed(db, room):
    return [
        {**body, "sha256": sha}
        for body, sha in db.execute(
            "select body,sha from extensions where room=%s order by id", (room,)
        )
    ]


def configured(url):
    """The name under which the operator configured this address, or nothing."""
    return next(
        (name for name, e in tool_runtime.servers().items() if e["url"] == url), None
    )


def summary(db, room, found, sha):
    others = [e for e in installed(db, room) if e["id"] != found.id]
    taken = {c["name"] for e in others for c in e["commands"]}
    if clash := sorted(taken & {c.name for c in found.commands}):
        raise HTTPException(409, f"Another extension has {clash[0]}.")
    old = next((e for e in installed(db, room) if e["id"] == found.id), None)
    new = found.model_dump(mode="json")
    return {
        "sha256": sha,
        "extension": new,
        "replaces": old and old["version"],
        "changed": [
            part
            for part in ("title", "author", "roles", "templates", "tools", "commands")
            if old and old[part] != new[part]
        ],
        "addresses": [
            {"url": tool.url, "configured": bool(configured(tool.url))}
            for tool in found.tools
        ],
    }


def drop(db, room, old):
    """Take away what this extension added. Finished work stays."""
    for template in old["templates"]:
        db.execute(
            "delete from mission_templates where room=%s and key=%s",
            (room, f"x-{old['id']}-{template['key']}"),
        )
    for tool in old["tools"]:
        server = configured(tool["url"])
        for name in tool["names"] if server else ():
            entry = (room, f"mcp.{server}.{name}")
            db.execute("delete from tool_grants where room=%s and tool=%s", entry)
            db.execute(
                "update registered_tools set enabled=false where room=%s and id=%s",
                entry,
            )


def routes(access):
    router = APIRouter(prefix="/extensions")

    @router.get("")
    def listing(authorization: str = Header()):
        with access(authorization, "plugin.list") as (db, room, _):
            active = {
                p
                for (p,) in db.execute(
                    "select plugin from installations where room=%s and version=1",
                    (room,),
                )
            }
            return {
                "installed": installed(db, room),
                "built_in": [
                    {"id": key, "title": entry["title"], "installed": key in active}
                    for key, entry in plugins.CATALOG.items()
                ],
            }

    @router.post("/preview")
    def preview(body: Text, authorization: str = Header(), x_owner: str = Header("")):
        with access(authorization, "plugin.install") as (db, room, _):
            plugins.owner(db, room, x_owner)
            sha = hashlib.sha256(body.text.encode()).hexdigest()
            return summary(db, room, read(db, room, body.text), sha)

    @router.put("")
    def install(body: Text, authorization: str = Header(), x_owner: str = Header("")):
        with access(authorization, "plugin.install") as (db, room, actor):
            plugins.owner(db, room, x_owner)
            # Roles are instructions to agents, so this asks like a new right does.
            passkeys.require_here(db, room, actor, authorization)
            sha = hashlib.sha256(body.text.encode()).hexdigest()
            if body.sha256 != sha:
                raise HTTPException(409, "This is not the text that was shown.")
            found = read(db, room, body.text)
            summary(db, room, found, sha)
            old = next((e for e in installed(db, room) if e["id"] == found.id), None)
            if not old and len(installed(db, room)) >= MOST_INSTALLED:
                raise HTTPException(409, "A sandbox holds 20 extensions.")
            if old:
                drop(db, room, old)
            for template in found.templates:
                db.execute(
                    """insert into mission_templates(room,key,version,author,body)
                    values(%s,%s,1,%s,%s)""",
                    (
                        room,
                        f"x-{found.id}-{template.key}",
                        actor,
                        Jsonb(template.model_dump(mode="json", exclude={"key"})),
                    ),
                )
            db.execute(
                """insert into extensions values(%s,%s,%s,%s,%s) on conflict(room,id)
                do update set sha=excluded.sha,body=excluded.body,
                installed_by=excluded.installed_by""",
                (room, found.id, sha, Jsonb(found.model_dump(mode="json")), actor),
            )
            db.execute(
                "update rooms set board_version=board_version+1 where id=%s", (room,)
            )
            return {"installed": found.id}

    @router.delete("/{extension}")
    def remove(
        extension: str, authorization: str = Header(), x_owner: str = Header("")
    ):
        with access(authorization, "plugin.remove") as (db, room, _):
            plugins.owner(db, room, x_owner)
            old = next((e for e in installed(db, room) if e["id"] == extension), None)
            if not old:
                raise HTTPException(404, "No such extension.")
            drop(db, room, old)
            db.execute(
                "delete from extensions where room=%s and id=%s", (room, extension)
            )
            db.execute(
                "update rooms set board_version=board_version+1 where id=%s", (room,)
            )
            return {"removed": extension}

    return router
