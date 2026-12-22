"""Authorized model dispatch and durable receipts for conversation replies."""

from dataclasses import asdict
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

import context_builder
import conversations
import languages
import model_adapters
import usage
from agent_registry import provider_secret
from coding import protected

SCHEMA = """
create table generation_runs(
 room bigint not null, id uuid not null, conversation uuid not null, agent uuid not null,
 actor text not null, nonce text not null, state text not null, route jsonb not null, receipt jsonb,
 created timestamptz not null default now(), primary key(room,id),
 unique(room,conversation,actor,nonce),
 foreign key(room,conversation) references conversations on delete cascade,
 foreign key(room,agent) references agents on delete cascade);
"""


class Request(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    agent: UUID
    preference: Literal["balanced", "economy", "quality"] = "balanced"
    model: str | None = Field(default=None, max_length=100)
    output_language: languages.Tag | None = None
    allow_external: bool = False


def choose(config, requested, characters):
    provider = config["provider"]
    if provider == "deterministic":
        return {
            "provider": provider,
            "model": "deterministic",
            "reason": "local deterministic mode",
            "fallbacks": [],
        }
    models = list(
        dict.fromkeys(
            filter(None, [config["model"], *config.get("alternative_models", [])])
        )
    )
    if requested.output_language:
        model_languages = config.get("model_languages", {})
        models = [
            model
            for model in models
            if languages.supports(
                model_languages.get(model, config["languages"]),
                [requested.output_language],
            )
        ]
    if provider == "external" or not models:
        raise HTTPException(409, "Select a model available through a server adapter.")
    if requested.model is not None:
        if requested.model not in models:
            raise HTTPException(
                422, "Choose a configured model that supports the requested language."
            )
        selected, reason = requested.model, "explicit model selection"
    elif requested.preference == "economy" or (
        requested.preference == "balanced" and characters < 700
    ):
        selected, reason = models[-1], "short or economy request"
    else:
        selected, reason = models[0], "quality preference or larger input"
    return {
        "provider": provider,
        "model": selected,
        "reason": reason,
        "fallbacks": []
        if requested.model
        else [name for name in models if name != selected][:2],
    }


def record(row):
    rid, state, route, receipt = row
    return {"id": rid, "state": state, "route": route, "receipt": receipt}


def run_model(route, secret, system, messages, limit):
    attempts: list[dict[str, str]] = []
    for model in [route["model"], *route["fallbacks"]]:
        try:
            result = model_adapters.complete(
                route["provider"], model, secret, system, messages, limit
            )
            state = "completed" if result.text.strip() else "empty"
            receipt = asdict(result)
            del receipt["text"]
            receipt.update(
                model=model, attempts=[*attempts, {"model": model, "state": state}]
            )
            return state, result.text[:8000], receipt
        except model_adapters.Rejected:
            attempts.append({"model": model, "state": "rejected"})
        except model_adapters.UnknownOutcome:
            attempts.append({"model": model, "state": "indeterminate"})
            return "indeterminate", "", {"attempts": attempts}
    return "failed", "", {"attempts": attempts}


def routes(access, store, policy):
    router = APIRouter(prefix="/conversations")

    @router.get("/{cid}/runs")
    def runs(cid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            conversations.require_thread(db, room, actor, cid)
            return [
                record(row)
                for row in db.execute(
                    """select id,state,route,receipt from generation_runs
                    where room=%s and conversation=%s and actor=%s order by created desc,id limit 50""",
                    (room, cid, actor),
                )
            ]

    @router.post("/{cid}/reply")
    def reply(cid: UUID, body: Request, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            thread = conversations.require_thread(db, room, actor, cid)
            if thread["owner"] != actor:
                raise HTTPException(403, "The conversation owner must request replies.")
            row = db.execute(
                """select id,state,route,receipt from generation_runs
                where room=%s and conversation=%s and actor=%s and nonce=%s""",
                (room, cid, actor, body.key),
            ).fetchone()
            if row:
                return record(row)
            agent = db.execute(
                """select g.config,g.revision,g.name from conversation_agents ca
                join agents g on g.room=ca.room and g.id=ca.agent
                where ca.room=%s and ca.conversation=%s and g.id=%s and g.owner=%s
                  and g.config->'permissions' ? 'conversation.reply'""",
                (room, cid, body.agent, actor),
            ).fetchone()
            if not agent:
                raise HTTPException(
                    403, "Choose an attached agent you own with reply permission."
                )
            config, revision, name = agent
            context = context_builder.build(db, room, cid, actor, body.agent, config)
            if body.output_language:
                context.system += (
                    "\nWrite the response in language " + body.output_language + "."
                )
            route = choose(
                config,
                body,
                len(context.system) + sum(len(m["content"]) for m in context.messages),
            )
            route["evidence"] = context.evidence
            route["output_language"] = body.output_language
            allowance = (
                0
                if route["provider"] == "deterministic"
                else context.allowance(config["max_output_tokens"])
            )
            usage.reserve(
                db, room, body.agent, allowance, config.get("token_budget", 30000)
            )
            provider = route["provider"]
            if provider != "deterministic" and not body.allow_external:
                raise HTTPException(
                    403,
                    "Confirm sending selected conversation context to the provider.",
                )
            secret = (
                provider_secret(db, room, body.agent, provider)
                if provider in ("openai", "anthropic")
                else ""
            )
            assignment = db.execute(
                """select k.digest from member_keys k join assignments a using(room,name)
                where a.room=%s and a.name=%s and a.human and k.expires>now()""",
                (room, actor),
            ).fetchone()
            if not assignment:
                raise HTTPException(403)
            rid = uuid4()
            db.execute(
                """insert into generation_runs(room,id,conversation,agent,actor,nonce,state,route,reserved_tokens)
                values(%s,%s,%s,%s,%s,%s,'running',%s,%s)""",
                (room, rid, cid, body.agent, actor, body.key, Jsonb(route), allowance),
            )
        state, text, receipt = run_model(
            route, secret, context.system, context.messages, config["max_output_tokens"]
        )
        with store.connect() as db:
            if not db.execute(
                "select 1 from rooms where id=%s for update", (room,)
            ).fetchone():
                raise HTTPException(404)
            current = db.execute(
                """select a.name,a.powers,a.role,r.security,k.digest,g.revision
                from rooms r join assignments a on r.id=a.room
                join member_keys k using(room,name) join agents g on g.room=r.id and g.owner=a.name
                where r.id=%s and a.name=%s and g.id=%s and r.expires>now() and k.expires>now()""",
                (room, actor, body.agent),
            ).fetchone()
            if state != "indeterminate" and (
                not current
                or current[4] != assignment[0]
                or current[5] != revision
                or not policy.check(current[:4], "studio.write", room)
            ):
                state = "cancelled"
            if state == "completed":
                receipt["cursor"] = conversations.append(
                    db, room, cid, "agent:" + name, str(rid), "assistant", text
                )
            return record(
                db.execute(
                    """update generation_runs set state=%s,receipt=%s,charged_tokens=%s
                where room=%s and id=%s returning id,state,route,receipt""",
                    (
                        state,
                        Jsonb(receipt),
                        receipt.get("input_tokens", 0) + receipt.get("output_tokens", 0)
                        if "input_tokens" in receipt
                        else None,
                        room,
                        rid,
                    ),
                ).fetchone()
            )

    return router
