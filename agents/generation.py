"""Authorized model dispatch and durable receipts for conversation replies."""

from dataclasses import asdict
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from agents import conversations, ledger, model_adapters, model_router, usage
from core import languages
from knowledge import context_builder
from security.access_control import protected

choose = model_router.choose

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


def record(row):
    rid, state, route, receipt = row
    return {"id": rid, "state": state, "route": route, "receipt": receipt}


def calls(store, room, reference, route, tokens, output, check, approved=False):
    """Gate and record each request of one step, each in its own short transaction.

    `check` rereads the authorization under the sandbox lock. It returns False if the
    request may no longer be sent."""

    def before(ordinal, model):
        with store.connect() as db:
            if not db.execute(
                "select 1 from rooms where id=%s for update", (room,)
            ).fetchone() or not check(db):
                return "The authorization for this request has ended."
            call = {
                "provider": route["provider"],
                "model": model,
                "reason": route["reason"] if ordinal == 1 else "fallback after refusal",
                "tokens": tokens,
                "output": output,
            }
            try:
                ledger.sending(db, room, reference, ordinal, call, approved=approved)
            except ledger.Refused as error:
                return str(error)
        return None

    def after(ordinal, outcome, receipt):
        with store.connect() as db:
            ledger.answered(db, room, reference, ordinal, outcome, receipt)

    return before, after


def run_model(route, secret, system, messages, limit, gate=None):
    before, after = gate or (lambda *_: None, lambda *_: None)
    attempts: list[dict[str, str]] = []
    for ordinal, model in enumerate([route["model"], *route["fallbacks"]], 1):
        refused = before(ordinal, model)
        if refused:
            return "failed", "", {"attempts": attempts, "reason": refused}
        try:
            result = model_adapters.complete(
                route["provider"], model, secret, system, messages, limit
            )
            text = result.text.replace(secret, "[redacted]") if secret else result.text
            text = text.replace("\x00", "")
            state = "completed" if text.strip() else "empty"
            if result.incomplete:
                state = "incomplete"
            receipt = asdict(result)
            del receipt["text"]
            if result.input_tokens is None or result.output_tokens is None:
                # Half a count would look like a whole one.
                for name in ("input_tokens", "output_tokens", "cached_tokens"):
                    del receipt[name]
                receipt["usage"] = "not reported"
            receipt.update(
                model=model,
                selected_model=route["model"],
                attempts=[*attempts, {"model": model, "state": state}],
            )
            after(ordinal, state, receipt)
            return state, text, receipt
        except model_adapters.Rejected as refusal:
            attempts.append({"model": model, "state": "rejected"})
            if str(refusal):
                attempts[-1]["status"] = str(refusal)
            after(ordinal, "rejected", {})
        except model_adapters.UnknownOutcome:
            attempts.append({"model": model, "state": "indeterminate"})
            after(ordinal, "indeterminate", {})
            return "indeterminate", "", {"attempts": attempts}
        except Exception:  # noqa: BLE001 - a hosted request may already be charged.
            state = (
                "failed" if route["provider"] == "deterministic" else "indeterminate"
            )
            attempts.append({"model": model, "state": state})
            after(ordinal, state, {})
            return state, "", {"attempts": attempts}
    return "failed", "", {"attempts": attempts}


def enqueue(db, room, cid, actor, body, config, revision, context, *, intent="reply"):
    route = choose(
        config,
        body,
        context.allowance(0),
        required_json=intent == "mission_plan",
        stats=model_router.recent(db, room, body.agent),
    )
    route["evidence"] = context.evidence
    route["intent"] = intent
    route["agent_revision"] = revision
    route["output_language"] = body.output_language
    allowance = (
        0
        if route["provider"] == "deterministic"
        else context.allowance(config["max_output_tokens"])
    )
    held = usage.reserve(
        db,
        room,
        body.agent,
        allowance,
        config.get("token_budget", 30000),
        route,
        config["max_output_tokens"],
    )
    provider = route["provider"]
    # Asking for this reply is the approval, because only the agent's owner can.
    if (
        ledger.unknown_cost(provider, "native", route.get("model") or "", False)
        and ledger.policy(db, room, body.agent) == "refuse"
    ):
        raise HTTPException(409, "Work of unknown cost is not allowed in this sandbox.")
    if provider != "deterministic" and not body.allow_external:
        raise HTTPException(
            403,
            "Confirm sending selected conversation context to the provider.",
        )
    credential = db.execute(
        "select sha256(ciphertext) from agent_credentials where room=%s and agent=%s",
        (room, body.agent),
    ).fetchone()
    if provider in ("openai", "anthropic") and not credential:
        raise HTTPException(409, "Configure the agent's provider key first.")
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
        values(%s,%s,%s,%s,%s,%s,'queued',%s,%s)""",
        (room, rid, cid, body.agent, actor, body.key, Jsonb(route), allowance),
    )
    if allowance:
        ledger.begin(db, room, held, reference=f"reply:{rid}", requests=1)
    db.execute(
        """insert into generation_jobs(room,run,revision,actor_digest,credential_digest,context)
        values(%s,%s,%s,%s,%s,%s)""",
        (
            room,
            rid,
            revision,
            assignment[0],
            credential[0] if credential else None,
            Jsonb(
                {
                    "system": context.system,
                    "intent": intent,
                    "messages": context.messages,
                    "limit": config["max_output_tokens"],
                }
            ),
        ),
    )
    return record((rid, "queued", route, None))


def routes(access):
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
                """select g.config,g.revision from conversation_agents ca
                join agents g on g.room=ca.room and g.id=ca.agent
                where ca.room=%s and ca.conversation=%s and g.id=%s and g.owner=%s
                  and g.config->'permissions' ? 'conversation.reply'""",
                (room, cid, body.agent, actor),
            ).fetchone()
            if not agent:
                raise HTTPException(
                    403, "Choose an attached agent you own with reply permission."
                )
            config, revision = agent
            context = context_builder.build(db, room, cid, actor, body.agent, config)
            if body.output_language:
                context.system += (
                    "\nWrite the response in language " + body.output_language + "."
                )
            return enqueue(db, room, cid, actor, body, config, revision, context)

    return router
