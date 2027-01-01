"""Reviewed built-ins only. A room cannot install Python packages or shell commands."""

from base64 import b64decode
from typing import Literal

import httpx
import wasmtime as wasm
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from security import access_control as acl

SCHEMA = """
create table if not exists installations(
 room bigint references rooms on delete cascade, plugin text, version int,
 primary key(room,plugin));
create table if not exists shared_tools(
 room bigint, plugin text default 'wasm', name text, author text, code bytea,
 primary key(room,name),foreign key(room,plugin) references installations on delete cascade);
"""
CATALOG = {
    "github": {
        "title": "GitHub",
        "permissions": [
            "Send an owner/repository name to GitHub",
            "Read public repository metadata",
        ],
    },
    "wasm": {
        "title": "WebAssembly tools",
        "permissions": [
            "Share small integer functions in this room",
            "Run shared functions without filesystem or network access",
        ],
    },
    "hosted": {
        "title": "Hosted agent",
        "permissions": [
            "Owner only: send a prompt and model to OpenAI",
            "Bill the supplied API key for this request",
        ],
    },
}
Plugin = Literal["github", "wasm", "hosted"]


class Install(BaseModel):
    version: int
    permissions: list[str]
    enabled: bool


class Tool(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,47}$")
    code: str = Field(max_length=5500)


class Hosted(BaseModel):
    model_config = {"extra": "forbid"}
    model: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,80}$")
    prompt: str = Field(min_length=1, max_length=4000)


class Repository(BaseModel):
    model_config = {"extra": "forbid"}
    repo: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}/[a-zA-Z0-9_.-]{1,100}$")


def execute(code: bytes, value: int):
    if len(code) > 4096 or not code.startswith(b"\0asm"):
        raise HTTPException(400, "Expected a WebAssembly binary up to 4 KiB.")
    config = wasm.Config()
    config.consume_fuel = True
    engine = wasm.Engine(config)
    try:
        module = wasm.Module(engine, code)
        if module.imports:
            raise HTTPException(400, "Imports are disabled.")
        with wasm.Store(engine) as store:
            store.set_limits(
                memory_size=65536, table_elements=64, instances=1, tables=1, memories=1
            )
            store.set_fuel(50000)
            run = wasm.Instance(store, module, []).exports(store).get("run")
            if (
                not isinstance(run, wasm.Func)
                or run.type(store).params != [wasm.ValType.i32()]
                or run.type(store).results != [wasm.ValType.i32()]
            ):
                raise HTTPException(400, "Export run(i32) returning i32.")
            return run(store, value)
    except (wasm.WasmtimeError, wasm.Trap) as exc:
        raise HTTPException(
            400, "Invalid module, trap or execution limit reached."
        ) from exc


def owner(db, room, key):
    stored = db.execute("select owner from rooms where id=%s", (room,)).fetchone()[0]
    if not acl.is_owner(stored, key):
        raise HTTPException(403, "Owner permission required.")


def installed(db, room, plugin):
    if not db.execute(
        "select 1 from installations where room=%s and plugin=%s and version=1",
        (room, plugin),
    ).fetchone():
        raise HTTPException(403, "Plugin is not installed.")


def routes(access):
    router = APIRouter()

    @router.get("/plugins")
    def catalog(authorization: str = Header()):
        with access(authorization, "plugin.list") as (db, room, _actor):
            active = {
                p
                for (p,) in db.execute(
                    "select plugin from installations where room=%s and version=1",
                    (room,),
                )
            }
            tools = db.execute(
                "select name,author from shared_tools where room=%s order by name",
                (room,),
            )
            return {
                "plugins": [
                    {"id": key, "version": 1, "installed": key in active, **data}
                    for key, data in CATALOG.items()
                ],
                "tools": [{"name": n, "author": a} for n, a in tools],
            }

    @router.put("/plugins/{plugin}")
    def configure(
        plugin: Plugin,
        body: Install,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        with access(
            authorization, "plugin.install" if body.enabled else "plugin.remove"
        ) as (db, room, _actor):
            owner(db, room, x_owner)
            if body.version != 1 or body.permissions != CATALOG[plugin]["permissions"]:
                raise HTTPException(409, "Refresh and review the current permissions.")
            if body.enabled:
                db.execute(
                    "insert into installations values(%s,%s,1) on conflict do nothing",
                    (room, plugin),
                )
            else:
                db.execute(
                    "delete from installations where room=%s and plugin=%s",
                    (room, plugin),
                )
            return {"installed": body.enabled}

    @router.post("/tools")
    def share(body: Tool, authorization: str = Header()):
        with access(authorization, "tool.share") as (db, room, actor):
            installed(db, room, "wasm")
            try:
                code = b64decode(body.code, validate=True)
            except ValueError as exc:
                raise HTTPException(400, "Invalid base64") from exc
            execute(code, 0)
            if not db.execute(
                "insert into shared_tools(room,name,author,code) values(%s,%s,%s,%s) on conflict do nothing",
                (room, body.name, actor, code),
            ).rowcount:
                raise HTTPException(409, "Tool name taken.")
            return {"name": body.name, "author": actor}

    @router.post("/tools/{name}")
    def invoke(name: str, value: int, authorization: str = Header()):
        if not -(2**31) <= value < 2**31:
            raise HTTPException(400, "Expected a signed 32-bit integer.")
        with access(authorization, "tool.invoke") as (db, room, _actor):
            installed(db, room, "wasm")
            row = db.execute(
                "select code from shared_tools where room=%s and name=%s", (room, name)
            ).fetchone()
            if not row:
                raise HTTPException(404)
            code = row[0]
        return {"result": execute(code, value)}

    @router.post("/plugins/github/lookup")
    def lookup(
        body: Repository,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        if body.repo.split("/")[1] in (".", ".."):
            raise HTTPException(400)
        with access(authorization, "github.lookup") as (db, room, _actor):
            installed(db, room, "github")
            if db.execute(
                "select 1 from rooms where id=%s and security='key'", (room,)
            ).fetchone():
                owner(db, room, x_owner)
        return lookup_repo(body)

    @router.post("/plugins/hosted/run")
    def hosted(
        body: Hosted,
        x_provider_key: str = Header(),
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        with access(authorization, "hosted.run") as (db, room, _actor):
            owner(db, room, x_owner)
            installed(db, room, "hosted")
        return run_hosted(body, x_provider_key)

    return router


def lookup_repo(body: Repository):
    if body.repo.split("/")[1] in (".", ".."):
        raise HTTPException(400)
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            data = (
                client.get("https://api.github.com/repos/" + body.repo)
                .raise_for_status()
                .json()
            )
        return {
            k: data.get(k)
            for k in (
                "full_name",
                "description",
                "default_branch",
                "open_issues_count",
            )
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Public repository unavailable.") from exc


def run_hosted(body: Hosted, x_provider_key: str):
    try:
        with httpx.Client(timeout=60, trust_env=False) as client:
            data = (
                client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": "Bearer " + x_provider_key},
                    json={
                        "model": body.model,
                        "messages": [{"role": "user", "content": body.prompt}],
                        "max_completion_tokens": 512,
                    },
                )
                .raise_for_status()
                .json()
            )
        return {
            "text": data["choices"][0]["message"]["content"].replace(
                x_provider_key, "[redacted]"
            ),
            # The provider's name for the call, to look it up on their side.
            "id": str(data.get("id") or "").replace(x_provider_key, "[redacted]"),
        }
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        raise HTTPException(502, "Hosted request failed.") from exc
