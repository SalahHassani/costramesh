import asyncio
import logging
import os
import random
import re
import secrets
import time
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Full, LifoQueue
from typing import Literal

import psycopg
from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, PrivateAttr, SecretStr, ValidationError
from starlette.routing import Route

import lifecycle
import recovery
import schema
import signing
from agents import (
    agent_contract,
    agent_messages,
    agent_registry,
    agent_runs,
    capabilities,
    chat_turns,
    connect,
    conversations,
    diagnosis,
    gateway,
    generation,
    isolated_tools,
    ledger,
    rights,
    roster,
    tool_runtime,
    usage,
    wake,
    worker_runtime,
    worker_status,
)
from bridges import mcp_http
from core import api_state, events, metrics, secret_files, task_stream
from core import limits as model_limits
from core.app_role import app_url, grant, may_own
from knowledge import agent_memory, knowledge_index, resources, shared_memory
from knowledge import entries as knowledge
from missions import (
    agreements,
    analytics,
    artifact_checks,
    brief,
    coding,
    collaboration,
    control_room,
    coordination,
    deliverable,
    evaluation,
    example,
    extensions,
    federation,
    footprint,
    live_view,
    mission_log,
    operations,
    orchestration,
    planning,
    receipts,
    repositories,
    tasks,
    teamwork,
    templates,
    workspaces,
)
from missions import notice as missions
from security import access_control as acl
from security import (
    audit_chain,
    grants,
    invitations,
    leaks,
    membership,
    outbound,
    passkeys,
    plugins,
    vault,
    websocket_access,
)
from security import events as security
from web import circles, notify, studio

LOG = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("web") / "static"
may_create = security.may_create
POWERS = [
    "message",
    "task.claim",
    "task.create",
    "task.assign",
    "task.review",
    "resource.read",
    "resource.write",
    "resource.share",
    "tool.invoke",
    "memory.write",
    "agent.invite",
    "sandbox.admin",
]


secret_store = vault.SecretStore()


auth = acl.Authenticator()
policy = acl.PolicyEngine()


class Join(BaseModel):
    signer: str | None = Field(default=None, max_length=64)
    signing_scope: str = ""
    persistent: bool = False
    api_key: SecretStr | None = Field(default=None, max_length=128)
    sandbox_id: str = Field(max_length=100)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    cursor: int = Field(default=0, ge=0, lt=2**63)
    work_cursor: int = Field(default=0, ge=0, lt=2**63)
    # The history that the cursors come from, as the last "joined" named it.
    history: str | None = Field(default=None, max_length=36)
    _history: str = PrivateAttr(default="")
    _replay: list[str] = PrivateAttr(default_factory=list)
    _work_events: list[dict] = PrivateAttr(default_factory=list)
    _reset: bool = PrivateAttr(default=False)
    capabilities: list[str] = []
    # What an agent that takes turns is good at, in its own words.
    about: str = Field(default="", max_length=300)
    _chat: dict | None = PrivateAttr(default=None)
    _stale: bool = PrivateAttr(default=False)
    human: bool = False
    role: Literal["coordinator", "worker", "observer"] = "worker"
    # Set by /mcp only, which holds the key itself and so has nothing to sign with.
    _hosted: bool = PrivateAttr(default=False)

    @property
    def key_digest(self):
        return acl.digest(self.api_key.get_secret_value()) if self.api_key else None


class Post(BaseModel):
    # Send although it looks like a secret. Never works for keys of CostraMesh.
    allow: bool = False
    # Which chat turn this answers, and the last message its writer had read.
    turn: int | None = Field(default=None, ge=0)
    read: int | None = Field(default=None, ge=0, lt=2**63)
    signature: str | None = Field(default=None, max_length=128)
    text: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    key: str = Field(min_length=1, max_length=100)


class Title(BaseModel):
    title: str = Field(max_length=80, pattern=r"\S")


def title_of(goal):
    """The first line that says something is short enough to name a sandbox."""
    lines = (line.strip() for line in goal.splitlines())
    return next((line for line in lines if line), "")[:80].strip() or None


class GoalFile(BaseModel):
    id: str = Field(max_length=64)
    version: int = Field(ge=1)


class GoalFiles(BaseModel):
    files: list[GoalFile] = Field(min_length=1, max_length=20)


class Admin(BaseModel):
    sandbox_id: str
    owner: str
    action: Literal["rotate", "close", "extend", "recover"]
    name: str = Field(default="owner", pattern=r"^[a-zA-Z0-9_-]{1,32}$")


class AuditLog:
    def write(self, db, room, name, action):
        db.execute(
            "insert into audit(room,actor,action) values(%s,%s,%s)",
            (room, name, action),
        )


audit = AuditLog()


def token():
    return "sbx_" + secrets.token_urlsafe(24)


class StorageBackend:
    def __init__(self):
        self.idle: LifoQueue[psycopg.Connection] = LifoQueue(maxsize=16)

    def close_idle(self):
        while True:
            try:
                self.idle.get_nowait().close()
            except Empty:
                return

    def reader(self):
        db = self.connect()
        db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        db.read_only = True
        return db

    @contextmanager
    def read_transaction(self):
        """One consistent snapshot. It never waits for a writer and never delays one."""
        # Cache only idle connections. Never share a transaction or retain it during a wait.
        try:
            db = self.idle.get_nowait()
        except Empty:
            db = self.reader()
        if db.closed:
            db = self.reader()
        try:
            with db.transaction():
                yield db
        except BaseException:
            db.close()
            raise
        if not db.closed:
            try:
                self.idle.put_nowait(db)
            except Full:
                db.close()

    def connect(self):
        return psycopg.connect(self.url)

    def owner(self):
        """The database's owner, for what the app account may not do."""
        return psycopg.connect(self.owner_url)

    def setup(self, url):
        self.close_idle()
        self.url = url
        with self.connect() as db:
            if not may_own(db):
                # The app account. The owner's account updates the database.
                row = db.execute("select revision from mesh_schema").fetchone()
                if row[0] != schema.VERSION:
                    raise RuntimeError("The database needs an update. Run python -m ")
                return
            self.owner_url = url
            previous = schema.begin(db)
            db.execute("""
   create table if not exists rooms(
    id bigserial primary key, invite text unique, owner text, security text default 'open',
    expires timestamptz default now()+interval '7 days');
   create table if not exists assignments(
    room bigint references rooms on delete cascade, name text, powers text[], capabilities text[],
    human boolean, role text default 'coordinator', primary key(room,name));
   create table if not exists messages(
    id bigserial primary key, room bigint references rooms on delete cascade,
    name text, body text, nonce text, sent timestamptz default now(), unique(room,name,nonce));
   create table if not exists audit(
    room bigint references rooms on delete cascade, actor text, action text, at timestamptz default now());
   """)

            db.execute(signing.SCHEMA)
            db.execute(acl.SCHEMA)
            db.execute(federation.SCHEMA)
            db.execute(mission_log.SCHEMA)
            db.execute(invitations.SCHEMA)
            db.execute(tasks.SCHEMA)
            db.execute(coding.SCHEMA)
            db.execute(studio.SCHEMA)
            db.execute(circles.SCHEMA)
            db.execute(task_stream.SCHEMA)
            db.execute(wake.SCHEMA)
            db.execute(resources.SCHEMA)
            db.execute(grants.SCHEMA)
            db.execute(plugins.SCHEMA)
            db.execute(vault.SCHEMA)
            db.execute(outbound.SCHEMA)
            db.execute(collaboration.SCHEMA)
            schema.migrate(db, previous)
            grant(db)

    def expire(self):
        with self.connect() as db:
            if policy.check("system", "expire", None):
                db.execute("select mesh_remove_expired()")
                db.execute("delete from circles where expires<=now()")
                db.execute("delete from peer_links where expires<=now()")


store = StorageBackend()


def expire():
    """Remove what has expired. A failure must not stop the server or later attempts."""
    try:
        store.expire()
    except psycopg.Error as error:
        LOG.error("Expired sandboxes were not removed: %s", type(error).__name__)


housekeeping = lifecycle.Schedule()
notary = audit_chain.Schedule()


def take_back_rights():
    with store.connect() as db:
        rights.expire(db)


async def sweep():
    while True:
        await asyncio.sleep(10)
        await asyncio.to_thread(expire)
        await asyncio.to_thread(take_back_rights)
        await asyncio.to_thread(housekeeping.run, store.connect)
        await asyncio.to_thread(notary.run, store.connect)


@asynccontextmanager
async def lifespan(app):
    pulse.reset()
    secret_files.load()
    url = os.getenv("DATABASE_URL")
    embedded_worker = os.getenv("MESH_EMBEDDED_WORKER", "1")
    if embedded_worker not in ("0", "1"):
        raise ValueError("MESH_EMBEDDED_WORKER must be 0 or 1.")
    # How many background jobs, so also native agent runs, go at the same time.
    lanes = os.getenv("MESH_WORKER_LANES") or "2"
    if lanes not in [str(number) for number in range(1, 9)]:
        raise ValueError("MESH_WORKER_LANES must be a number from 1 to 8.")
    if not url and embedded_worker == "0":
        raise ValueError("Disabling the embedded worker requires DATABASE_URL.")
    lifecycle.settings()
    model_limits.check()
    notify.configuration()
    audit_chain.settings()
    ledger.prices()
    ledger.guesses()
    drain = int(os.getenv("MESH_DRAIN_SECONDS") or 0)
    websocket_access.configured_origins(os.getenv("MESH_BROWSER_ORIGINS", ""))
    if not url:
        from core.local_db import open_server

        data = Path(os.getenv("PG_LOCAL_DIR", ".data/postgres")).resolve()
        data.parent.mkdir(parents=True, exist_ok=True)
        local = open_server(data)
        url = local.get_uri()
    try:
        store.setup(url)
        if not os.getenv("DATABASE_URL"):
            # Work as the account that cannot rewrite the audit records.
            store.close_idle()
            store.url = app_url(url)
        expire()
        limits.reset()
        rates.reset()
        processes.start(store.connect)
        events.news.start(store.connect)
        api_state.drain(processes.leaving, drain)
        task = asyncio.create_task(sweep())
        alive = asyncio.create_task(processes.run(store.connect))
        sender = asyncio.create_task(wake.run(store, policy))
        phone = asyncio.create_task(notify.run(store))
        worker_stop = asyncio.Event()
        worker = (
            asyncio.create_task(
                worker_runtime.run(store, policy, worker_stop, int(lanes))
            )
            if embedded_worker == "1"
            else None
        )
        try:
            yield
        finally:
            worker_stop.set()
            try:
                if worker:
                    await worker
            finally:
                sender.cancel()
                phone.cancel()
                task.cancel()
                alive.cancel()
                await asyncio.gather(sender, phone, task, alive, return_exceptions=True)
                await asyncio.to_thread(events.news.stop)
                processes.stop(store.connect)
    finally:
        store.close_idle()
        if not os.getenv("DATABASE_URL"):
            local.cleanup()


# Larger than every permitted upload. It also covers callers who are not known yet.
MAX_BODY = 6 * 1024 * 1024
# The built-in pages for the API load scripts from another company into the origin of the
# office. The description itself stays at /openapi.json.
app = FastAPI(lifespan=lifespan, max_body_size=MAX_BODY, docs_url=None, redoc_url=None)


# These take a guess at a secret from anybody, or fill the disk. Every call counts.
OPEN = (
    "/sandboxes",
    "/admin",
    "/invitations/redeem",
    "/membership/requests",
    "/peer/",
    "/connect/redeem",
    "/connect/progress",
    "/passkeys/login",
    "/passkeys/recover",
)
OPEN_PER_MINUTE, REFUSED_PER_MINUTE = 60, 240


async def counted(address, kind, usual):
    most = api_state.setting(f"MESH_{kind.upper()}_PER_MINUTE", usual)
    try:
        return await asyncio.to_thread(limits.count, store.connect, address, kind, most)
    except psycopg.Error:
        return True  # Without the database the request fails by itself.


@app.middleware("http")
async def protect_responses(request: Request, call_next):
    if security.foreign(request):
        return JSONResponse({"detail": "This site may not change anything."}, 403)
    address = request.client.host if request.client else "unknown"
    if limits.waits(address) or (
        request.method == "POST"
        and request.url.path.startswith(OPEN)
        and not await counted(address, "open", OPEN_PER_MINUTE)
    ):
        return JSONResponse(
            {"detail": "Too many requests from this address. Try again in a minute."},
            429,
            {"Retry-After": str(limits.waits(address))},
        )
    wait = rates.take(address, api_state.allowance("MESH_ADDRESS_REQUESTS", 3000))
    if wait and request.url.path not in ("/ready", "/health", "/worker-ready"):
        return JSONResponse(
            {
                "detail": f"Too many requests from this address. Wait {wait} seconds"
                " and try again."
            },
            429,
            {"Retry-After": str(wait)},
        )
    response = await call_next(request)
    if response.status_code == 401:
        await counted(address, "refused", REFUSED_PER_MINUTE)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if response.headers.get("content-type", "").startswith("text/html"):
        for name, value in security.PAGE_HEADERS.items():
            # A receipt page allows less than other pages, and keeps that.
            response.headers.setdefault(name, value)
    if "authorization" in request.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = [
        {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(
        {"detail": errors}, status_code=422, headers={"Cache-Control": "no-store"}
    )


processes = api_state.Processes()
limits = api_state.Limits()
# Far above what a person or a working agent needs. They stop a loop that floods.
rates = api_state.Rates()


def slow_down(key, most, what):
    wait = rates.take(key, most)
    if wait:
        raise HTTPException(
            429,
            f"Too many {what}. Wait {wait} seconds and try again.",
            {"Retry-After": str(wait)},
        )


def session(authorization):
    """The participant behind a session token, in whichever process they are connected."""
    with store.read_transaction() as db:
        return api_state.find(db, authorization)


def chat_changed(authorization):
    """Let open pages of the sandbox look at once."""
    from anyio import from_thread

    found = session(authorization)
    if found:
        from_thread.run_sync(events.news.wake, found.sandbox_id)


# These actions only read. They use one snapshot instead of the sandbox lock, are not
# audited and do not use the change limit. PostgreSQL refuses a write in them.
READS = frozenset(
    (
        "read",
        "task.read",
        "workspace.read",
        "resource.list",
        "resource.read",
        "plugin.list",
        "outbound.list",
        "mission.read",
        "mission.inbox",
        "membership.read",
        "peer.read",
        "studio.read",
        "code.read",
    )
)


# Decisions that a person has to make.
HUMAN = frozenset(
    (
        "code.review",
        "memory.approve",
        "outbound.review",
        "vault.manage",
        "mission.manage",
        "membership.read",
        "membership.review",
        "peer.read",
        "peer.manage",
    )
)


@contextmanager
def access(authorization, action):
    # Coordinators watch live pages. Those reads need the same power as a change, but they
    # are not changes, so they do not use the change limit or fill the audit trail.
    watching = action == "mission.observe"
    if watching:
        action = "mission.manage"
    needs_human = action in HUMAN
    reading = watching or action in READS
    transaction = store.read_transaction if reading else store.connect
    denied = j = None
    try:
        with transaction() as db:
            j = api_state.find(db, authorization)
            if not j or not auth.accept(j):
                raise HTTPException(401)
            if needs_human and not j.human:
                raise HTTPException(
                    403,
                    "A human session must approve facts."
                    if action == "memory.approve"
                    else "A human session is required.",
                )
            row = db.execute(
                """select r.id,a.name,a.powers,a.role,r.security,
                  set_config('mesh.actor',a.name,true)
                from rooms r join assignments a on r.id=a.room
                where r.invite=%s and r.expires>now() and a.name=%s"""
                + ("" if reading else " for update of r"),
                (j.sandbox_id, j.name),
            ).fetchone()
            if not row:
                raise HTTPException(404)
            if not auth.valid(db, row[0], row[4], j):
                denied = row[0]
                raise HTTPException(401)
            if not policy.check(row[1:5], action, row[0]):
                denied = row[0]
                raise HTTPException(403)
            if reading:
                reads = api_state.allowance("MESH_MEMBER_READS", 1200)
                slow_down((row[0], j.name, "read"), reads, "reads")
            else:
                most = api_state.member_writes()
                slow_down((row[0], j.name, "write"), most, "changes")
                reason = collaboration.guard(db, row[0], j.name)
                if reason:
                    raise HTTPException(429, reason, {"Retry-After": "60"})
            yield db, row[0], j.name
            if not reading:
                if j.key_digest:
                    passkeys.touch(db, row[0], j.key_digest)
                audit.write(db, row[0], j.name, action)
    finally:
        # Only now, because this transaction held the sandbox and was rolled back.
        if j and denied is not None:
            security.refused(store.connect, denied, j.name, action)
    if action == "resource.read":
        # A download is recorded before its content leaves, without holding the sandbox.
        with store.connect() as db:
            if not db.execute(
                "select 1 from rooms where id=%s for key share", (row[0],)
            ).fetchone():
                raise HTTPException(404)
            audit.write(db, row[0], j.name, action)
    if action == "plan":
        from anyio import from_thread

        from_thread.run_sync(events.news.wake, j.sandbox_id)


app.include_router(agent_registry.routes(access))
app.include_router(diagnosis.routes(access))
app.include_router(agent_runs.routes(access, policy))
app.include_router(agent_messages.routes(access))
app.include_router(teamwork.routes(access))
app.include_router(tool_runtime.routes(access))
app.include_router(workspaces.routes(access))
app.include_router(operations.routes(access))
app.include_router(gateway.routes(access, store, policy))
app.include_router(orchestration.routes(access))
app.include_router(capabilities.routes(access))
app.include_router(agent_memory.routes(access))
app.include_router(shared_memory.routes(access))
app.include_router(audit_chain.routes(access))
app.include_router(footprint.routes(access))
app.include_router(control_room.routes(access))
app.include_router(artifact_checks.routes(access, policy))
app.include_router(worker_status.routes(access))
app.include_router(conversations.routes(access))
app.include_router(leaks.routes(access))
app.include_router(rights.routes(access, session, store))
app.include_router(passkeys.routes(access, session, store, audit))
app.include_router(repositories.routes(access))
app.include_router(roster.routes(access))
app.include_router(chat_turns.routes(access, session, chat_changed))
app.include_router(connect.routes(access, session, store))
app.include_router(knowledge.routes(access))
app.include_router(knowledge_index.routes(access))
app.include_router(planning.routes(access))
app.include_router(example.routes(access))
app.include_router(deliverable.routes(access))
app.include_router(receipts.routes(access, store))
app.include_router(isolated_tools.routes(access))
app.include_router(coordination.routes(access))
app.include_router(templates.routes(access))
app.include_router(generation.routes(access))
app.include_router(ledger.routes(access))
app.include_router(usage.routes(access))
app.include_router(analytics.routes(access))
app.include_router(evaluation.routes(access))
app.include_router(agent_contract.routes(access))
app.include_router(security.routes(access))
app.include_router(membership.routes(access, store, auth, policy, audit))
app.include_router(circles.routes(access))
app.include_router(studio.routes(access))
app.include_router(coding.routes(access))


@app.get("/room.js")
def room_script():
    return FileResponse(STATIC / "room.js", media_type="text/javascript")


@app.get("/places.js")
def places_script():
    return FileResponse(STATIC / "places.js")


@app.get("/live.js")
def live_script():
    return FileResponse(STATIC / "live.js")


@app.get("/chat.js")
def chat_script():
    return FileResponse(STATIC / "chat.js")


@app.get("/theme.css")
def theme_styles():
    return FileResponse(STATIC / "theme.css")


@app.get("/passkeys.js")
def passkey_script():
    return FileResponse(STATIC / "passkeys.js")


@app.get("/roster.js")
def roster_script():
    return FileResponse(STATIC / "roster.js")


@app.get("/connect.js")
def connect_script():
    return FileResponse(STATIC / "connect.js")


@app.get("/release.js")
def release_script():
    return FileResponse(STATIC / "release.js", media_type="text/javascript")


@app.get("/office.js")
def office_script():
    return FileResponse(STATIC / "office.js", media_type="text/javascript")


@app.get("/office_trail.js")
def office_trail_script():
    return FileResponse(STATIC / "office_trail.js", media_type="text/javascript")


@app.get("/office_control.js")
def office_control_script():
    return FileResponse(STATIC / "office_control.js", media_type="text/javascript")


@app.get("/office_missions.js")
def office_missions_script():
    return FileResponse(STATIC / "office_missions.js", media_type="text/javascript")


@app.get("/office_tasks.js")
def office_tasks_script():
    return FileResponse(STATIC / "office_tasks.js", media_type="text/javascript")


@app.get("/office_admin.js")
def office_admin_script():
    return FileResponse(STATIC / "office_admin.js", media_type="text/javascript")


@app.get("/office_memory.js")
def office_memory_script():
    return FileResponse(STATIC / "office_memory.js", media_type="text/javascript")


@app.get("/charts.js")
def chart_script():
    return FileResponse(STATIC / "charts.js", media_type="text/javascript")


@app.get("/office.css")
def office_styles():
    return FileResponse(STATIC / "office.css", media_type="text/css")


@app.get("/mission_workspace.js")
def mission_workspace_script():
    return FileResponse(STATIC / "mission_workspace.js", media_type="text/javascript")


@app.get("/membership.js")
def membership_script():
    return FileResponse(STATIC / "membership.js")


@app.get("/studio.js")
def studio_script():
    return FileResponse(STATIC / "studio.js", media_type="text/javascript")


app.include_router(wake.routes(access))
app.include_router(invitations.routes(access, store, auth, policy, audit))
app.include_router(federation.routes(access, store, policy))
app.include_router(grants.routes(access))
app.include_router(resources.routes(access, store.connect))
app.include_router(plugins.routes(access))
app.include_router(outbound.routes(access, audit, secret_store, store.connect))
app.include_router(missions.routes(access, policy))
app.include_router(collaboration.routes(access, policy, audit))


@app.get("/release")
def release_report():
    return FileResponse(STATIC / "release.html")


@app.get("/backup-age")
def backup_age(authorization: str = Header(default="")):
    """Hours since the newest backup of a server run with ./costra, for its members."""
    with access(authorization, "read"):
        folder = os.getenv("MESH_BACKUPS", "")
        found = recovery.dated(Path(folder)) if folder and Path(folder).is_dir() else []
        if not found:
            return {"kept": bool(folder), "hours": None}
        made = datetime.strptime(found[-1].name, recovery.DATED).replace(tzinfo=UTC)
        return {
            "kept": True,
            "hours": round((datetime.now(UTC) - made).total_seconds() / 3600, 1),
        }


@app.get("/ready")
def readiness():
    if processes.leaving.is_set():
        raise HTTPException(503, "This process is about to stop.")
    try:
        with store.connect() as db:
            if db.execute("select revision from mesh_schema").fetchone() == (
                schema.VERSION,
            ):
                return {"ready": True, "schema": schema.VERSION}
    except psycopg.Error:
        pass
    raise HTTPException(503, "Storage unavailable")


@app.get("/worker-ready")
def worker_ready():
    try:
        with store.read_transaction() as db:
            if worker_status.capacity(db)["ready"]:
                return {"ready": True}
    except psycopg.Error:
        pass
    raise HTTPException(503, "No live background worker")


@app.get("/peers.js")
def peer_script():
    return FileResponse(STATIC / "peers.js")


@app.get("/missions.js")
def mission_script():
    return FileResponse(STATIC / "missions.js")


@app.get("/coding.js")
def coding_script():
    return FileResponse(STATIC / "coding.js", media_type="text/javascript")


@app.get("/workspace.css")
def workspace_styles():
    return FileResponse(STATIC / "workspace.css", media_type="text/css")


@app.get("/result.js")
def result_script():
    return FileResponse(STATIC / "result.js", media_type="text/javascript")


@app.get("/extensions.js")
def extensions_script():
    return FileResponse(STATIC / "extensions.js", media_type="text/javascript")


@app.get("/workspace.js")
def workspace_script():
    return FileResponse(STATIC / "workspace.js", media_type="text/javascript")


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.post("/sandboxes")
def create(
    response: Response,
    body: acl.Create | None = None,
    x_creation_code: str = Header(default=""),
):
    if not may_create(x_creation_code):
        raise HTTPException(403, "A creation code is required on this server.")
    if not auth.accept("creator") or not policy.check("creator", "create", None):
        raise HTTPException(403)
    security = body.security if body else "open"
    persistent = bool(body and body.persistent)
    invite, owner = token(), secrets.token_urlsafe(32)
    with store.connect() as db:
        room, expiry = db.execute(
            """insert into rooms(invite,owner,security,expires)
            values(%s,%s,%s,case when %s then 'infinity'::timestamptz
                else now()+interval '7 days' end)
            returning id,nullif(expires,'infinity'::timestamptz)""",
            (invite, acl.owner_digest(owner), security, persistent),
        ).fetchone()
        acl.act(db, body.name if security == "key" and body else "owner")
        audit.write(db, room, "owner", "create")
        response.headers["Cache-Control"] = "no-store"
        result = {"sandbox_id": invite, "owner": owner, "expires": expiry}
        if body and body.share:
            db.execute("update rooms set share_learning=true where id=%s", (room,))
        goal = body.goal.strip() if body else ""
        if body and goal:
            # A goal that holds a key is refused, and then no sandbox is made.
            leaks.guard(db, room, goal)
            db.execute("update rooms set title=%s where id=%s", (title_of(goal), room))
            planning.save_mission(
                db,
                room,
                body.name if security == "key" else "owner",
                planning.Mission(revision=0, objective=goal),
            )
        if security == "key" and body:
            result["api_key"] = acl.issue(
                db,
                room,
                acl.Member(name=body.name, human=True, role="coordinator", hours=168),
                permanent=persistent,
            )["api_key"]
        if persistent:
            result["invitation_code"] = membership.create_invitation(db, room)
        return result


def named(db, room):
    title = db.execute("select title from rooms where id=%s", (room,)).fetchone()[0]
    return {"title": title or "Untitled"}


@app.get("/sandbox")
def sandbox(authorization: str = Header()):
    with access(authorization, "task.read") as (db, room, _):
        return named(db, room)


@app.put("/sandbox")
def rename_sandbox(body: Title, authorization: str = Header()):
    with access(authorization, "mission.manage") as (db, room, _):
        title = title_of(body.title)
        leaks.guard(db, room, title)
        db.execute("update rooms set title=%s where id=%s", (title, room))
        return named(db, room)


@app.post("/sandbox/goal")
def goal_files(body: GoalFiles, authorization: str = Header()):
    """Note the exact versions of the files that say what is wanted."""
    with access(authorization, "mission.manage") as (db, room, actor):
        found = []
        for item in body.files:
            row = db.execute(
                """select f.name from files f join versions v using(room,id)
                where f.room=%s and f.id=%s and v.version=%s and not f.restricted""",
                (room, item.id, item.version),
            ).fetchone()
            if not row:
                raise HTTPException(404, "No such file.")
            found.append({**item.model_dump(), "name": row[0]})
        current = planning.mission(db, room) or {
            "revision": 0,
            "objective": "The goal is in: " + ", ".join(f["name"] for f in found),
        }
        kept = {k: v for k, v in current.items() if k in planning.Mission.model_fields}
        planning.save_mission(db, room, actor, planning.Mission(**kept), found)
        db.execute(
            "update rooms set title=coalesce(title,%s) where id=%s",
            (title_of(found[0]["name"]), room),
        )
        made = named(db, room)
    # Read the files now, so that every agent gets their text with them.
    for item in body.files:
        resources.text_of(access, store.connect, authorization, item.id, item.version)
    return made


@app.post("/keys")
def issue_key(
    member: acl.Member, authorization: str = Header(), x_owner: str = Header(default="")
):
    with access(authorization, "key.issue") as (db, room, actor):
        plugins.owner(db, room, x_owner)
        passkeys.require(db, room, actor, session(authorization).key_digest)
        if (
            member.name == actor
            or not db.execute(
                "select 1 from rooms where id=%s and security='key'", (room,)
            ).fetchone()
        ):
            raise HTTPException(403)
        # A key that still works is replaced because somebody else may have it.
        if db.execute(
            "select 1 from member_keys where room=%s and name=%s and expires>now()",
            (room, member.name),
        ).fetchone():
            acl.revoke(db, room, member.name)
        result = acl.issue(db, room, member)
        audit.write(db, room, actor, "issued-to " + member.name)
        return result


@app.post("/keys/revoke")
def revoke_key(
    member: acl.Revoke, authorization: str = Header(), x_owner: str = Header(default="")
):
    with access(authorization, "key.revoke") as (db, room, actor):
        plugins.owner(db, room, x_owner)
        passkeys.require(db, room, actor, session(authorization).key_digest)
        if (
            member.name == actor
            or not db.execute(
                "select 1 from rooms where id=%s and security='key'", (room,)
            ).fetchone()
        ):
            raise HTTPException(403)
        pending = db.execute(
            "delete from invitations where room=%s and name=%s", (room, member.name)
        ).rowcount
        if not pending and not acl.revoke(db, room, member.name):
            raise HTTPException(404)
        audit.write(db, room, actor, "revoked-from " + member.name)
        return {"revoked": True}


@app.post("/admin")
def admin(cmd: Admin, authorization: str = Header(default="")):
    with store.read_transaction() as db:
        row = db.execute(
            "select id,owner from rooms where invite=%s and expires>now()",
            (cmd.sandbox_id,),
        ).fetchone()
    if not row or not auth.accept("owner"):
        raise HTTPException(404)
    if not acl.is_owner(row[1], cmd.owner):
        security.refused(store.connect, row[0], "", "owner")
        raise HTTPException(404)
    with store.connect() as db:
        if not db.execute(
            "select 1 from rooms where id=%s and invite=%s and expires>now() for update",
            (row[0], cmd.sandbox_id),
        ).fetchone():
            raise HTTPException(404)
        acl.act(db, "owner")
        room = row[0]
        if not policy.check("owner", cmd.action, room):
            raise HTTPException(403)
        audit.write(db, room, "owner", cmd.action)
        if cmd.action == "close":
            # Where people use passkeys, closing needs one of them. Recovery stays open.
            if db.execute("select 1 from passkeys where room=%s", (room,)).fetchone():
                found = session(authorization)
                if not found or found.sandbox_id != cmd.sandbox_id:
                    raise HTTPException(403, passkeys.CONFIRM)
                passkeys.require(db, room, found.name, found.key_digest)
            db.execute("select mesh_close_room(%s,%s)", (room, row[1]))
            return {"closed": True}
        if cmd.action == "recover":
            # The owner lost their key, or a restored backup made all keys invalid.
            if not (
                kept := db.execute(
                    "select expires='infinity' from rooms where id=%s and security='key'",
                    (room,),
                ).fetchone()
            ):
                raise HTTPException(409, "Only a protected sandbox has member keys.")
            acl.revoke(db, room, cmd.name)
            member = acl.Member(
                name=cmd.name, human=True, role="coordinator", hours=168
            )
            result = acl.issue(db, room, member, permanent=kept[0])
            return {**result, "sandbox_id": cmd.sandbox_id}
        if cmd.action == "rotate":
            db.execute("delete from invitations where room=%s", (room,))
            db.execute(
                "delete from connect_codes where room=%s and used is null", (room,)
            )
            membership.reset_invitation(db, room)
        invite = token() if cmd.action == "rotate" else cmd.sandbox_id
        expiry = db.execute(
            "update rooms set invite=%s,expires=expires+%s*interval '7 days' where id=%s returning nullif(expires,'infinity'::timestamptz)",
            (invite, int(cmd.action == "extend"), room),
        ).fetchone()[0]
        return {"sandbox_id": invite, "expires": expiry}


def denied(db, room, actor, action):
    """Say who may do it, so an agent asks that person instead of trying again."""
    if actor[2] == "coordinator" or "task." + action not in acl.MANAGE:
        return "Task action denied."
    names = [
        name
        for (name,) in db.execute(
            """select name from assignments where room=%s and role='coordinator'
            order by human desc,name limit 3""",
            (room,),
        )
    ]
    return (
        f"Task action denied. Only a coordinator may {action} tasks in this sandbox, "
        f"and {actor[0]} is {actor[2]}. Ask {' or '.join(names) or 'one'} in the chat."
    )


def messages(db, room, cursor):
    rows = db.execute(
        """select id,m.name,body,sent,human,nonce,signer,signature from messages m join assignments using(room,name)
    where room=%s and id>%s order by id limit 100""",
        (room, cursor),
    )
    return [
        {
            "type": "message",
            "cursor": i,
            "identity": name,
            "human": human,
            "text": body,
            "sent": sent.isoformat(),
            "signature": signature,
            "signer": signer,
            "nonce": nonce if signature else None,
            "mentions": re.findall(r"@([\w-]+)", body),
        }
        for i, name, body, sent, human, nonce, signer, signature in rows
    ]


app.include_router(task_stream.routes(access, session, messages))
app.include_router(metrics.routes(store))
app.include_router(events.routes(access, session))


@app.get("/messages")
def history(
    authorization: str = Header(),
    after: int = Query(default=0, ge=0, lt=2**63),
    before: int | None = Query(default=None, ge=1, lt=2**63),
):
    """Messages after a cursor, or the hundred before one for reading back."""
    with access(authorization, "read") as (db, room, _name):
        if before is not None:
            first = db.execute(
                """select coalesce(min(id),0) from (select id from messages
                where room=%s and id<%s order by id desc limit 100) earlier""",
                (room, before),
            ).fetchone()[0]
            if not first:
                return []
            return [m for m in messages(db, room, first - 1) if m["cursor"] < before]
        return messages(db, room, after)


@app.get("/tasks")
def board_snapshot(authorization: str = Header()):
    with access(authorization, "task.read") as (db, room, name):
        return visible_tasks(db, room, name)


def visible_tasks(db, room, name):
    actor = db.execute(
        "select name,powers,role,security from assignments join rooms on room=id where room=%s and name=%s",
        (room, name),
    ).fetchone()
    items = tasks.snapshot(db, room, name)
    handed = agreements.hand_ins(db, room)
    for item in items:
        if item["id"] in handed:
            item["hand_in"] = handed[item["id"]]
    for item in items:
        item["actions"] = [
            action
            for action in item["actions"]
            if policy.check(actor, "task." + action, room)
        ]
    return items


def write(j, post):
    """One message or task change of an agent that has no open page."""
    if isinstance(post, dict):
        post = Post(**post)
    j.work_cursor = 2**62
    response = exchange(j, 2**62, post)[0]
    events.news.wake(j.sandbox_id)
    if response and response["type"] == "error":
        raise ValueError(response["message"])
    return response or {"type": "ack", "key": post.key}


app.router.routes.append(
    Route(
        "/mcp",
        mcp_http.Endpoint(
            app,
            store.connect,
            processes,
            Join,
            write,
            lambda: websocket_access.configured_origins(
                os.getenv("MESH_BROWSER_ORIGINS", "")
            ),
        ),
        methods=["POST"],
    )
)


def woken(authorization):
    found = session(authorization)
    if found:
        events.news.wake(found.sandbox_id)


app.include_router(agreements.routes(access, woken))
app.include_router(live_view.routes(access, woken))
app.include_router(brief.routes(access, store.connect))
app.include_router(extensions.routes(access))


def move_on(j):
    """A silent or absent agent loses its turn. An open page notices it."""
    with store.connect() as db:
        row = db.execute(
            "select id from rooms where invite=%s for update", (j.sandbox_id,)
        ).fetchone()
        if row:
            chat_turns.move_on(db, row[0])


def exchange(j, cursor, post=None, joining=False, previous=None):
    """One step of an open page. It borrows a database connection only for the step, so
    pages that wait cost none."""
    if post is None and not joining:
        # One snapshot, so open pages never wait for work or delay it.
        with store.read_transaction() as db:
            return advance(db, j, cursor, None, False, previous)
    # Serialize writes per room so a later cursor never commits first.
    try:
        with store.connect() as db:
            return advance(db, j, cursor, post, joining, previous)
    except PermissionError as error:
        if error.args:
            security.refused(store.connect, error.args[0], j.name, "join")
        raise


def advance(db, j, cursor, post, joining, previous):
    writing = joining or post is not None
    row = db.execute(
        "select id,board_version,security,signing_scope::text,expires='infinity' from rooms where invite=%s and expires>now()"
        + (" for update" if writing else ""),
        (j.sandbox_id,),
    ).fetchone()
    if not row:
        raise PermissionError
    room, version, security, j.signing_scope, j.persistent = row
    if not auth.valid(db, room, security, j):
        raise PermissionError(room)
    if writing and j.key_digest:
        passkeys.touch(db, room, j.key_digest)
    if joining:
        if not policy.check(j.name, "join", room):
            raise PermissionError
        db.execute(
            "insert into assignments(room,name,powers,capabilities,human,role) values (%s,%s,%s,%s,%s,%s) on conflict do nothing",
            (room, j.name, POWERS, j.capabilities, j.human, j.role),
        )
        identity = db.execute(
            "select human from assignments where room=%s and name=%s",
            (room, j.name),
        ).fetchone()
        if identity[0] != j.human:
            raise PermissionError(room)
        audit.write(db, room, j.name, "join")
        if "turns" in j.capabilities and not j.human:
            chat_turns.joined(db, room, j.name, j.about)
        j._history, j._replay = events.history(db), []
        newest = db.execute(
            "select coalesce(max(id),0) from messages where room=%s", (room,)
        ).fetchone()[0]
        other = j.history is not None and j.history != j._history
        if cursor and (other or cursor > newest):
            cursor = j.cursor = 0
            j._replay.append("messages")
        if other:
            j.work_cursor = 0
    actor = db.execute(
        "select name,powers,role from assignments where room=%s and name=%s",
        (room, j.name),
    ).fetchone()
    if actor:
        actor = (*actor, security)
    if not actor or not policy.check(actor, "read", room):
        raise PermissionError
    response = None
    board = None
    if isinstance(post, tasks.Command):
        if "tasks" not in j.capabilities or not policy.check(
            actor, "task." + post.action, room
        ):
            return (
                {
                    "type": "error",
                    "key": post.key,
                    "message": denied(db, room, actor, post.action),
                },
                version,
                actor,
                None,
                [],
            )
        leak = leaks.refused(db, room, post.value)
        try:
            reason = collaboration.guard(db, room, j.name)
            if leak:
                raise ValueError(leaks.WARNING[leak])
            if (
                reason
                and not db.execute(
                    "select 1 from task_requests where room=%s and actor=%s and nonce=%s",
                    (room, j.name, post.key),
                ).fetchone()
            ):
                raise ValueError(reason)
            tid, changed = tasks.apply(db, room, j.name, post)
            if changed:
                version += 1
                db.execute(
                    "update rooms set board_version=%s where id=%s", (version, room)
                )
                audit.write(db, room, j.name, f"task.{post.action} {tid}")
            response = {"type": "ack", "key": post.key, "id": tid}
        except ValueError as exc:
            response = {"type": "error", "key": post.key, "message": str(exc)}
    elif post:
        if not policy.check(actor, "post", room):
            return (
                {"type": "error", "key": post.key, "message": "Posting denied."},
                version,
                actor,
                None,
                [],
            )
        protected = security == "key"
        if (
            protected
            and not j._hosted
            and not signing.valid(
                j.signer,
                post.signature,
                signing.payload(j.signing_scope, j.name, j.human, post.key, post.text),
            )
        ):
            response = {
                "type": "error",
                "key": post.key,
                "message": "A valid session signature is required.",
            }
        duplicate = db.execute(
            "select 1 from messages where room=%s and name=%s and nonce=%s",
            (room, j.name, post.key),
        ).fetchone()
        reason = collaboration.guard(db, room, j.name, post.text)
        if not reason and not j.human:
            reason = chat_turns.refusal(
                db, room, j.name, "turns" in j.capabilities, post.turn
            )
        leak = leaks.refused(db, room, post.text, post.allow)
        if response is not None:
            pass
        elif leak:
            response = {
                "type": "error",
                "key": post.key,
                "message": leaks.WARNING[leak],
                "leak": leak,
            }
        elif reason and not duplicate:
            response = {"type": "error", "message": reason, "key": post.key}
        elif inserted := db.execute(
            "insert into messages(room,name,body,nonce,signer,signature) values(%s,%s,%s,%s,%s,%s) on conflict do nothing returning id",
            (
                room,
                j.name,
                post.text,
                post.key,
                j.signer if protected else None,
                post.signature if protected else None,
            ),
        ).fetchone():
            if protected:
                wake.enqueue(
                    db,
                    room,
                    set(re.findall(r"@([\w-]+)", post.text)) - {j.name},
                    "mention",
                    inserted[0],
                )
            audit.write(db, room, j.name, "post")
            if j.human:
                chat_turns.person_wrote(db, room, post.text)
            else:
                chat_turns.agent_wrote(db, room, j.name, post.text, post.read)
    if "turns" in j.capabilities:
        j._chat = chat_turns.view(db, room)
        j._stale = chat_turns.expired(db, room, chat_turns.state(db, room))
    if "tasks" in j.capabilities:
        if not policy.check(actor, "task.read", room):
            raise PermissionError
        if version != previous:
            board = visible_tasks(db, room, j.name)
    if (
        security == "key"
        and "mission-events" in j.capabilities
        and policy.check(actor, "read", room)
    ):
        other = joining and j.history is not None and j.history != j._history
        if other or (joining and j.work_cursor > events.newest(db, room)):
            j.work_cursor, j._reset = 0, True  # This database is older than the reader.
            j._replay.append("events")
        j._work_events = events.after(db, room, j.work_cursor)
    return (
        response,
        version,
        actor,
        board,
        messages(db, room, cursor),
    )


class Pulse:
    """Tell open pages whether their sandbox has anything new. While notices from the
    database arrive they answer that. Otherwise one query does it for all pages.

    Only a hint to look sooner. The page's own step reads the data and checks access, and
    it also runs every two seconds, so a revoked page ends without any news.
    """

    EVERY = 0.25

    def __init__(self):
        self.reset()

    def reset(self):
        """Start again with the event loop of a new server."""
        self.pages: Counter[str] = Counter()
        self.marks: dict[str, tuple] = {}
        self.read, self.reading = 0.0, asyncio.Lock()

    @property
    def pause(self):
        """The shortest time between two steps of one page. A server with many pages
        takes more changes together, so that it stays free for the agents."""
        return min(1, 0.1 + self.pages.total() / 200)

    def look(self, rooms):
        with store.read_transaction() as db:
            return {
                invite: tuple(mark)
                for invite, *mark in db.execute(
                    """select r.invite,r.board_version,
                      (select max(m.id) from messages m where m.room=r.id),
                      (select max(e.cursor) from work_events e where e.room=r.id)
                    from rooms r where r.invite=any(%s)""",
                    (rooms,),
                )
            }

    async def mark(self, room):
        """The newest entries of a sandbox, or nothing when they are not known."""
        if events.news.live:
            return events.news.changes[room]
        async with self.reading:
            if time.monotonic() - self.read >= self.EVERY:
                try:
                    self.marks = await asyncio.to_thread(self.look, list(self.pages))
                except Exception:  # noqa: BLE001 - the page's own step reports the problem
                    self.marks = {}
                self.read = time.monotonic()
        return self.marks.get(room)


pulse = Pulse()
socket_admission = websocket_access.Admission()


@app.websocket("/stream")
async def stream(ws: WebSocket):
    origins = websocket_access.configured_origins(os.getenv("MESH_BROWSER_ORIGINS", ""))
    if not websocket_access.allowed(ws, origins):
        await ws.close(code=1008)
        return
    peer = ws.client.host if ws.client else "unknown"
    if limits.waits(peer):
        await ws.close(code=1013)
        return
    if not socket_admission.acquire(peer):
        await ws.close(code=1013)
        return
    try:
        await serve_socket(ws, peer)
    finally:
        socket_admission.release(peer)


endings: set[asyncio.Future] = set()


async def serve_socket(ws: WebSocket, address):
    await ws.accept()
    try:
        j = Join.model_validate(await asyncio.wait_for(ws.receive_json(), 10))
        if not auth.accept(j):
            raise PermissionError
        cursor = j.cursor
        token, life = "", processes.lives
        incoming = None
        pulse.pages[j.sandbox_id] += 1
        try:
            previous = None
            joining = True
            told = None
            post: Post | tasks.Command | None = None
            while life == processes.lives:
                # Taken before the step, so a change during it is seen as new afterwards.
                mark, stepped = await pulse.mark(j.sandbox_id), time.monotonic()
                response, previous, actor, board, rows = await asyncio.to_thread(
                    exchange, j, cursor, post, joining, previous
                )
                if post is not None:
                    events.news.wake(j.sandbox_id)
                if joining:
                    token = await asyncio.to_thread(
                        processes.open, store.connect, j, address
                    )
                    await ws.send_json(
                        {
                            "type": "joined",
                            "version": "0.1",
                            "capabilities": [
                                "basic",
                                "tasks",
                                "files",
                                "memory",
                                "plan",
                                "plugins",
                                "signing",
                            ],
                            "authorization": token,
                            "signing_scope": j.signing_scope,
                            "powers": actor[1],
                            "role": actor[2],
                            "security": actor[3],
                            **({"persistent": True} if j.persistent else {}),
                            "history": j._history,
                            # Cursors the client must forget, because they are stale.
                            **({"replay": j._replay} if j._replay else {}),
                        }
                    )
                    if "messages" in j._replay:
                        cursor = 0
                    joining = False
                if response:
                    await ws.send_json(response)
                elif post:
                    await ws.send_json({"type": "ack", "key": post.key})
                if board is not None:
                    await ws.send_json({"type": "tasks", "items": board})
                for message in rows:
                    await ws.send_json(message)
                    cursor = message["cursor"]
                if j._work_events or j._reset:
                    await ws.send_json(
                        {
                            "type": "mission-events",
                            "events": jsonable_encoder(j._work_events),
                            **({"reset": True} if j._reset else {}),
                        }
                    )
                    j._reset = False
                    if j._work_events:
                        j.work_cursor = j._work_events[-1]["cursor"]
                if j._chat and j._chat != told:
                    told = j._chat
                    await ws.send_json({"type": "chat", **told})
                if j._stale:
                    await asyncio.to_thread(move_on, j)
                    events.news.wake(j.sandbox_id)
                post = None
                if len(rows) == 100 or len(j._work_events) == 100:
                    continue
                # Keep the read alive across poll boundaries. Cancelling receive_json
                # at the same instant a command arrives can discard that command.
                if incoming is None:
                    incoming = asyncio.create_task(ws.receive_json())
                ready: set = set()
                while not ready:
                    left = events.LOOK - (time.monotonic() - stepped)
                    if (
                        left <= 0
                        or mark is None
                        or await pulse.mark(j.sandbox_id) != mark
                    ):
                        # Many changes in a row become one step of the page, and the
                        # pages of one sandbox do not all take it at the same moment.
                        soon = max(
                            pulse.pause - (time.monotonic() - stepped),
                            random.uniform(0, pulse.pause),
                        )
                        ready, _ = await asyncio.wait({incoming}, timeout=max(soon, 0))
                        break
                    heard = asyncio.create_task(
                        events.news.wait(
                            j.sandbox_id, left if events.news.live else 0.3
                        )
                    )
                    try:
                        ready, _ = await asyncio.wait(
                            {incoming, heard}, return_when=asyncio.FIRST_COMPLETED
                        )
                    finally:
                        heard.cancel()
                    ready.discard(heard)
                if not ready:
                    continue
                packet = incoming.result()
                incoming = None
                if isinstance(packet, dict) and "action" in packet:
                    post = tasks.Command.model_validate(packet)
                else:
                    post = Post.model_validate(packet)
            # This process was silent for so long that its sessions are gone.
            await ws.close(1012)
        finally:
            pulse.pages -= Counter([j.sandbox_id])
            # The session ends with its page, also when this task is cancelled meanwhile.
            ending = token and asyncio.ensure_future(
                asyncio.to_thread(processes.close, store.connect, token)
            )
            if ending:
                endings.add(ending)
                ending.add_done_callback(endings.discard)
            if incoming is not None:
                incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
            if ending:
                await asyncio.shield(ending)
    except WebSocketDisconnect:
        pass
    except api_state.TooMany:
        await ws.close(1013)
    except PermissionError:
        await counted(address, "refused", REFUSED_PER_MINUTE)
        await ws.close(1008)
    except (ValidationError, ValueError, TimeoutError, KeyError, RecursionError):
        await ws.close(1008)
