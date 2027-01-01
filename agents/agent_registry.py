"""Durable agent profiles, independent of provider credentials and connections."""

import secrets
from typing import Annotated, Literal
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Header, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents import agent_actions, model_router
from core import hooks, languages
from core.work_records import member_is_human
from security import access_control as acl
from security import passkeys, vault
from security.access_control import protected

SCHEMA = """
create table agents(
 room bigint not null, id uuid not null, owner text not null,
 name text not null, shared boolean not null, config jsonb not null,
 revision int not null default 1, worker text, heartbeat timestamptz,
 created timestamptz not null default now(), primary key(room,id),
 unique(room,owner,name), unique(room,worker),
 foreign key(room,owner) references assignments(room,name) on delete cascade,
 foreign key(room,worker) references assignments(room,name));
create table agent_credentials(
 room bigint not null, agent uuid not null, provider text not null, ciphertext bytea not null,
 primary key(room,agent), foreign key(room,agent) references agents(room,id) on delete cascade);
"""
Provider = Literal["deterministic", "external", "openai", "anthropic", "ollama"]
Permission = Literal[
    "conversation.reply",
    "knowledge.read",
    "knowledge.publish",
    "task.execute",
    "task.plan",
    "task.delegate",
    "task.review",
    "agent.message",
    "memory.recall",
    "memory.keep",
    "memory.verify",
]
Tag = Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]
Name = Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    description: str = Field(default="", max_length=500)
    provider: Provider = "deterministic"
    tool: Literal["", "claude-code", "codex", "a2a", "acp", "mcp"] = ""
    model: str = Field(default="", max_length=100)
    alternative_models: list[Tag] = Field(default_factory=list, max_length=8)
    model_languages: dict[Tag, list[languages.Tag]] = Field(
        default_factory=dict, max_length=9
    )
    model_specs: dict[Tag, model_router.ModelSpec] = Field(
        default_factory=dict, max_length=9
    )
    runtime_tools: set[agent_actions.ToolName] = Field(
        default_factory=lambda: set(agent_actions.TOOLS)
    )
    review_tools: set[agent_actions.ToolName] = Field(default_factory=set)
    capabilities: list[Tag] = Field(default_factory=list, max_length=32)
    languages: list[Tag] = Field(default_factory=list, max_length=16)
    # PostgreSQL keeps no zero character, so it is refused here.
    instructions: str = Field(default="", max_length=8000, pattern=r"^[^\x00]*$")
    rules: str = Field(default="", max_length=8000, pattern=r"^[^\x00]*$")
    permissions: set[Permission] = Field(default_factory=set)
    token_budget: int = Field(default=30_000, ge=0, le=1_000_000)
    max_output_tokens: int = Field(default=512, ge=1, le=4096)
    memory_budget: int = Field(default=4000, ge=0, le=20_000)
    shared: bool = False

    @model_validator(mode="after")
    def check_runtime_tools(self):
        if not self.review_tools.issubset(self.runtime_tools):
            raise ValueError("Review policies need a permitted tool.")
        if self.model_specs.keys() - {self.model, *self.alternative_models}:
            raise ValueError("Model metadata must name a configured model.")
        return self


class Edit(Profile):
    revision: int = Field(ge=1)


class Worker(BaseModel):
    name: str = acl.Name


def check_human(db, room, actor):
    protected(db, room)
    if not member_is_human(db, room, actor):
        raise HTTPException(403, "A human participant must configure agents.")


def owned(db, room, agent, actor):
    check_human(db, room, actor)
    row = db.execute(
        "select config,revision from agents where room=%s and id=%s and owner=%s",
        (room, agent, actor),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row


def profile_rows(db, room, actor, agent=None):
    rows = db.execute(
        """select a.id,a.owner,a.name,a.shared,a.config,a.revision,a.worker,
                  k.digest is not null and a.heartbeat>now()-interval '45 seconds',
                  c.provider is not null,
                  exists(select 1 from work_leases l where l.room=a.room and l.actor=a.worker and l.expires>now()),
                  (select t.status from work_tasks t where t.room=a.room and t.body->>'assignee'=a.id::text
                    and t.status in ('waiting','blocked','failed')
                    order by case t.status when 'blocked' then 0 when 'waiting' then 1 else 2 end limit 1),
                  (select gr.state from generation_runs gr where gr.room=a.room and gr.agent=a.id
                    order by gr.created desc,gr.id limit 1),
                  (select ar.state from agent_runs ar where ar.room=a.room and ar.agent=a.id
                    and ar.state not in ('completed','failed','cancelled')
                    order by array_position(array['running','indeterminate','waiting_for_human',
                      'waiting_for_tool','verifying','paused','ready'],ar.state) limit 1),
                  exists(select 1 from gateway_workers w join gateway_credentials gc
                    on gc.room=w.room and gc.id=w.credential where w.room=a.room and w.agent=a.id
                    and gc.revoked is null and gc.expires>now()
                    and w.heartbeat>now()-interval '45 seconds'),
                  (select w.runtime from gateway_workers w where w.room=a.room and w.agent=a.id
                    order by w.heartbeat desc nulls last limit 1),a.paused
        from agents a left join member_keys k on k.room=a.room and k.name=a.worker
            and k.expires>now()
        left join agent_credentials c on c.room=a.room and c.agent=a.id
        where a.room=%s and (a.owner=%s or a.shared or a.worker=%s)
          and (%s::uuid is null or a.id=%s)
        order by a.name,a.id limit 100""",
        (room, actor, actor, agent, agent),
    )
    for (
        aid,
        owner,
        name,
        shared,
        config,
        revision,
        worker,
        connected,
        credential,
        working,
        assigned,
        last_run,
        active_run,
        attached,
        runtime,
        paused,
    ) in rows:
        connected = connected or attached
        working = working or (
            config["provider"] == "external" and active_run == "running"
        )
        if config["provider"] == "external":
            status = "offline"
            if connected or working:
                status = (
                    "working"
                    if working
                    else "reserved"
                    if active_run == "ready"
                    else "waiting"
                    if active_run
                    else {
                        "waiting": "reserved",
                        "blocked": "waiting",
                        "failed": "error",
                    }.get(assigned, "available")
                )
        else:
            status = {
                "queued": "reserved",
                "running": "working",
                "indeterminate": "error",
                "failed": "error",
                "completed": "available",
            }.get(
                last_run,
                "available" if config["provider"] == "deterministic" else "offline",
            )
            if active_run:
                status = {
                    "ready": "reserved",
                    "running": "working",
                    "indeterminate": "error",
                }.get(active_run, "waiting")
            elif not last_run and (credential or config["provider"] == "ollama"):
                status = "available"
        result = {
            "id": aid,
            "owner": owner,
            "name": name,
            "shared": shared,
            "status": status,
            "description": config["description"],
            "capabilities": config["capabilities"],
            "languages": config["languages"],
            "runtime": (runtime or config.get("tool") or "external")
            if config["provider"] == "external"
            else "native",
            "paused": paused,
        }
        if actor in (owner, worker):
            result.update(config, revision=revision, worker=worker)
        if actor == owner:
            result["credential_configured"] = credential
        yield result


def provider_secret(db, room, agent, provider):
    row = db.execute(
        """select ciphertext from agent_credentials
        where room=%s and agent=%s and provider=%s""",
        (room, agent, provider),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Configure the agent's provider key first.")
    context = vault.agent_context(room, agent, provider)
    try:
        return vault.unseal(vault.root_key(False), row[0], context).decode()
    except (InvalidTag, ValueError) as exc:
        raise HTTPException(503, "Unable to open the agent's provider key.") from exc


def config_payload(body):
    return Jsonb(body.model_dump(mode="json", exclude={"name", "shared", "revision"}))


def routes(access):
    router = APIRouter(prefix="/agents")

    @router.get("")
    def directory(response: Response, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            response.headers["Cache-Control"] = "no-store"
            return list(profile_rows(db, room, actor))

    @router.post("", status_code=201)
    def create(body: Profile, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            check_human(db, room, actor)
            passkeys.require_here(db, room, actor, authorization)
            if (
                db.execute(
                    "select count(*) from agents where room=%s and owner=%s",
                    (room, actor),
                ).fetchone()[0]
                >= 25
            ):
                raise HTTPException(409, "Agent limit reached.")
            aid = uuid4()
            if not db.execute(
                """insert into agents(room,id,owner,name,shared,config) values(%s,%s,%s,%s,%s,%s)
                on conflict(room,owner,name) do nothing returning id""",
                (
                    room,
                    aid,
                    actor,
                    body.name.strip(),
                    body.shared,
                    config_payload(body),
                ),
            ).fetchone():
                raise HTTPException(409, "You already have an agent with that name.")
            return next(profile_rows(db, room, actor, aid))

    @router.put("/{aid}")
    def edit(aid: UUID, body: Edit, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            config, revision = owned(db, room, aid, actor)
            if set(body.permissions) - set(config["permissions"]):
                # More rights for an agent need the passkey of a member who has one.
                passkeys.require_here(db, room, actor, authorization)
            if revision != body.revision:
                raise HTTPException(409, "Reload the agent before editing.")
            name = body.name.strip()
            if db.execute(
                "select 1 from agents where room=%s and owner=%s and name=%s and id<>%s",
                (room, actor, name, aid),
            ).fetchone():
                raise HTTPException(409, "You already have an agent with that name.")
            if config["provider"] == "external" != body.provider:
                hooks.call("access_revoked", db, room, aid)
            if config["provider"] != body.provider:
                db.execute(
                    "delete from agent_credentials where room=%s and agent=%s",
                    (room, aid),
                )
            db.execute(
                """update agents set name=%s,shared=%s,config=%s,revision=revision+1,
                    worker=case when %s then worker end,
                    heartbeat=case when %s then heartbeat end
                where room=%s and id=%s""",
                (
                    name,
                    body.shared,
                    config_payload(body),
                    body.provider == "external",
                    body.provider == "external",
                    room,
                    aid,
                ),
            )
            hooks.call("team_changed", db, room)
            return next(profile_rows(db, room, actor, aid))

    @router.put("/{aid}/credential")
    def save_credential(
        aid: UUID,
        authorization: str = Header(),
        x_provider_key: str = Header(max_length=4096),
    ):
        with access(authorization, "studio.write") as (db, room, actor):
            config, _ = owned(db, room, aid, actor)
            provider = config["provider"]
            if provider not in ("openai", "anthropic"):
                raise HTTPException(409, "Choose a hosted provider first.")
            if (
                not x_provider_key.strip()
                or not x_provider_key.isascii()
                or not x_provider_key.isprintable()
            ):
                raise HTTPException(422, "Invalid provider key.")
            context = vault.agent_context(room, aid, provider)
            ciphertext = vault.seal(
                vault.root_key(True), x_provider_key.encode(), context
            )
            db.execute(
                """insert into agent_credentials(room,agent,provider,ciphertext) values(%s,%s,%s,%s)
                on conflict(room,agent) do update set provider=excluded.provider,ciphertext=excluded.ciphertext""",
                (room, aid, provider, ciphertext),
            )
            return {"credential_configured": True}

    @router.delete("/{aid}/credential")
    def clear_credential(aid: UUID, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            owned(db, room, aid, actor)
            db.execute(
                "delete from agent_credentials where room=%s and agent=%s", (room, aid)
            )
            return {"credential_configured": False}

    @router.put("/{aid}/worker")
    def bind(
        aid: UUID,
        body: Worker,
        authorization: str = Header(),
        x_worker_key: str = Header(max_length=128),
    ):
        with access(authorization, "studio.write") as (db, room, actor):
            config, _ = owned(db, room, aid, actor)
            if config["provider"] != "external":
                raise HTTPException(
                    409, "Select the external provider before attaching a worker."
                )
            key = db.execute(
                """select k.digest from member_keys k join assignments a using(room,name)
                where k.room=%s and k.name=%s and k.expires>now() and not a.human
                  and a.role<>'observer'""",
                (room, body.name),
            ).fetchone()
            if not key or not secrets.compare_digest(key[0], acl.digest(x_worker_key)):
                raise HTTPException(403, "Worker credentials unavailable.")
            if db.execute(
                "select 1 from agents where room=%s and worker=%s and id<>%s",
                (room, body.name, aid),
            ).fetchone():
                raise HTTPException(409, "That worker already has a profile.")
            db.execute(
                "update agents set worker=%s,heartbeat=null where room=%s and id=%s",
                (body.name, room, aid),
            )
            hooks.call("team_changed", db, room)
            return {"worker": body.name}

    @router.delete("/{aid}/worker")
    def detach(aid: UUID, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            owned(db, room, aid, actor)
            db.execute(
                "update agents set worker=null,heartbeat=null where room=%s and id=%s",
                (room, aid),
            )
            hooks.call("team_changed", db, room)
            return {"worker": None}

    @router.post("/{aid}/heartbeat")
    def heartbeat(aid: UUID, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            if not db.execute(
                """update agents set heartbeat=clock_timestamp()
                where room=%s and id=%s and worker=%s and config->>'provider'='external'
                returning id""",
                (room, aid, actor),
            ).fetchone():
                raise HTTPException(404)
            return {"status": "available"}

    return router
