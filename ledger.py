"""What work used and what it cost, with the source of every number.

Four kinds of amounts are kept apart and never added together: what a tool reported, what
CostraMesh estimated from the operator's price list, what a provider confirmed and what it
invoiced. An attempt whose usage nobody reported stays visible as unknown.
"""

import json
import os
from datetime import date
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

import planning
from coding import protected

SCHEMA = """
create table usage_records(
 room bigint not null references rooms on delete cascade, reference text not null,
 run uuid, step int, agent uuid, worker uuid, lease uuid unique, runtime text not null,
 model text not null default '', input_tokens bigint not null default 0,
 cached_input_tokens bigint not null default 0, output_tokens bigint not null default 0,
 amount_usd numeric(14,6), basis text not null default 'unknown'
   check(basis in ('unknown','reported','estimated')),
 settled boolean not null default false, created timestamptz not null default clock_timestamp(),
 primary key(room,reference), check((amount_usd is null)=(basis='unknown')));
create index usage_record_agent on usage_records(room,agent);
create table provider_statements(
 room bigint not null references rooms on delete cascade, key text not null,
 basis text not null check(basis in ('confirmed','invoiced')), provider text not null,
 starts date not null, ends date not null check(ends>=starts), tokens bigint,
 amount_usd numeric(14,6) not null check(amount_usd>=0), note text not null, actor text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,key));
create table usage_limits(
 room bigint not null references rooms on delete cascade,
 scope text not null check(scope in ('mission','agent','worker')), subject text not null,
 tokens bigint check(tokens>=0), amount_usd numeric(14,6) check(amount_usd>=0),
 warn_percent int not null check(warn_percent between 1 and 100),
 warned boolean not null default false, reached boolean not null default false,
 primary key(room,scope,subject), check(tokens is not null or amount_usd is not null));
insert into usage_records(room,reference,run,step,agent,worker,runtime,model,input_tokens,
  cached_input_tokens,output_tokens,amount_usd,basis,settled,created)
 select s.room,'run:'||s.run||':'||s.step,s.run,s.step,r.agent,(s.route->>'worker')::uuid,
  coalesce(nullif(s.route->>'runtime',''),'native'),
  coalesce(nullif(s.receipt->>'model',''),s.route->>'model',''),
  coalesce((s.receipt->>'input_tokens')::bigint,0),
  coalesce((s.receipt->>'cached_input_tokens')::bigint,(s.receipt->>'cached_tokens')::bigint,0),
  coalesce((s.receipt->>'output_tokens')::bigint,0),(s.receipt->>'cost_usd')::numeric,
  case when s.receipt->>'cost_usd' is null then 'unknown' else 'reported' end,
  coalesce(s.receipt ? 'input_tokens',false),s.started
 from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
 where s.receipt ? 'input_tokens' or s.route->>'provider'='external';
insert into usage_records(room,reference,agent,runtime,model,input_tokens,cached_input_tokens,
  output_tokens,settled,created)
 select room,'reply:'||id,agent,'native',coalesce(route->>'model',''),
  (receipt->>'input_tokens')::bigint,coalesce((receipt->>'cached_tokens')::bigint,0),
  (receipt->>'output_tokens')::bigint,true,created
 from generation_runs where receipt ? 'input_tokens' and receipt ? 'output_tokens';
"""
MILLION = Decimal(1_000_000)
Text = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[^\x00]*\S[^\x00]*$")
]
Tokens = Annotated[int, Field(ge=0, le=2**50)]
Amount = Annotated[Decimal, Field(ge=0, le=1_000_000, allow_inf_nan=False)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Limit(Model):
    """Without tokens and amount, the limit is removed."""

    scope: Literal["mission", "agent", "worker"] = "mission"
    subject: UUID | None = None
    tokens: Tokens | None = None
    amount_usd: Amount | None = None
    warn_percent: int = Field(default=80, ge=1, le=100)

    @model_validator(mode="after")
    def check_subject(self):
        if (self.scope == "mission") != (self.subject is None):
            raise ValueError("Name the agent or worker, and nothing for the mission.")
        return self


class Statement(Model):
    """A figure from the provider's own console or invoice."""

    key: str = Field(min_length=8, max_length=100, pattern=r"^[!-~]+$")
    basis: Literal["confirmed", "invoiced"]
    provider: Text
    starts: date
    ends: date
    amount_usd: Amount
    tokens: Tokens | None = None
    note: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def check_period(self):
        if self.ends < self.starts:
            raise ValueError("The period ends before it starts.")
        return self


class Price(Model):
    """US dollars for a million tokens."""

    input: Amount
    output: Amount
    cached_input: Amount | None = None


@lru_cache(maxsize=4)
def parse_prices(text):
    try:
        return {name: Price(**item) for name, item in json.loads(text).items()}
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("MESH_MODEL_PRICES is not a valid price list.") from error


def prices():
    return parse_prices(os.getenv("MESH_MODEL_PRICES") or "{}")


def estimate(model, tokens, cached, output):
    price = prices().get(model)
    if not price:
        return None
    cached = min(cached, tokens)
    rate = price.input if price.cached_input is None else price.cached_input
    total = (tokens - cached) * price.input + cached * rate + output * price.output
    return round(total / MILLION, 6)


def figures(values, model=""):
    """Normalise one usage report. The amount keeps the name of its source."""
    model = values.get("model") or model
    tokens = values.get("input_tokens") or 0
    cached = values.get("cached_input_tokens") or values.get("cached_tokens") or 0
    output = values.get("output_tokens") or 0
    amount, basis = values.get("cost_usd"), "reported"
    if amount is None:
        amount, basis = estimate(model, tokens, cached, output), "estimated"
    else:
        amount = round(Decimal(str(amount)), 6)
    return (
        model,
        tokens,
        cached,
        output,
        amount,
        basis if amount is not None else "unknown",
    )


def begin(db, room, run, step, worker, lease, runtime):
    """Note an attempt before it spends anything, so none can be missing later."""
    db.execute(
        """insert into usage_records(room,reference,run,step,agent,worker,lease,runtime)
        values(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            f"run:{run['id']}:{step}",
            run["id"],
            step,
            run["agent"],
            worker,
            lease,
            runtime,
        ),
    )


def settle(db, room, agent, lease, values):
    """Complete an attempt once. A repeated or later report changes nothing."""
    model, tokens, cached, output, amount, basis = figures(values)
    if not tokens and not output and amount is None:
        return False
    row = db.execute(
        """update usage_records set model=%s,input_tokens=%s,cached_input_tokens=%s,
        output_tokens=%s,amount_usd=%s,basis=%s,settled=true
        where room=%s and agent=%s and lease=%s and not settled returning worker""",
        (model, tokens, cached, output, amount, basis, room, agent, lease),
    ).fetchone()
    if row:
        notice(db, room, agent, row[0])
    return bool(row)


def record(db, room, reference, agent, values, route, run=None, step=None):
    """A finished model call of a native agent. Its tokens come from the provider."""
    if "input_tokens" not in values:
        return
    model, tokens, cached, output, amount, basis = figures(
        values, route.get("model") or ""
    )
    db.execute(
        """insert into usage_records(room,reference,run,step,agent,runtime,model,input_tokens,
          cached_input_tokens,output_tokens,amount_usd,basis,settled)
        values(%s,%s,%s,%s,%s,'native',%s,%s,%s,%s,%s,%s,true) on conflict do nothing""",
        (
            room,
            reference,
            run,
            step,
            agent,
            model,
            tokens,
            cached,
            output,
            amount,
            basis,
        ),
    )
    notice(db, room, agent)


def reconcile(db, room, reference, agent, tokens, route, run=None, step=None):
    """A person looked the total up. Which part was output is not known, so no price."""
    db.execute(
        """insert into usage_records(room,reference,run,step,agent,runtime,model,input_tokens,settled)
        values(%s,%s,%s,%s,%s,'native',%s,%s,true) on conflict do nothing""",
        (room, reference, run, step, agent, route.get("model") or "", tokens),
    )
    notice(db, room, agent)


LIMITS = """select l.scope,l.subject,l.tokens,l.amount_usd,l.warn_percent,l.warned,l.reached,
    coalesce(sum(u.input_tokens+u.output_tokens),0)::bigint,coalesce(sum(u.amount_usd),0),
    count(u.reference) filter (where u.amount_usd is null)
  from usage_limits l left join usage_records u on u.room=l.room and (l.scope='mission'
    or (l.scope='agent' and u.agent::text=l.subject)
    or (l.scope='worker' and u.worker::text=l.subject))
  where l.room=%s and (%s or l.scope='mission' or (l.scope='agent' and l.subject=%s)
    or (l.scope='worker' and l.subject=%s))
  group by l.room,l.scope,l.subject order by l.scope,l.subject"""


def limits(db, room, agent=None, worker=None, every=False):
    """The limits that apply, with what counts against them. Amounts include estimates."""
    names = [
        "scope",
        "subject",
        "tokens",
        "amount_usd",
        "warn_percent",
        "warned",
        "reached",
        "used_tokens",
        "used_usd",
        "unpriced_attempts",
    ]
    return [
        dict(zip(names, row))
        for row in db.execute(LIMITS, (room, every, str(agent), str(worker)))
    ]


def share(limit):
    """How much of a limit is used, by its fuller part."""
    parts = [
        Decimal(used) / Decimal(most) if most else Decimal(1)
        for used, most in (
            (limit["used_tokens"], limit["tokens"]),
            (limit["used_usd"], limit["amount_usd"]),
        )
        if most is not None
    ]
    return max(parts)


def notice(db, room, agent, worker=None):
    """Tell the mission once when a limit is near, and once when it is reached."""
    for limit in limits(db, room, agent, worker):
        used = share(limit)
        for flag, kind, reached in (
            ("warned", "usage.warning", used * 100 >= limit["warn_percent"]),
            ("reached", "usage.limit_reached", used >= 1),
        ):
            if reached and not limit[flag]:
                db.execute(
                    f"""update usage_limits set {flag}=true
                    where room=%s and scope=%s and subject=%s""",
                    (room, limit["scope"], limit["subject"]),
                )
                planning.event(
                    db,
                    room,
                    None,
                    "system:usage",
                    kind,
                    scope=limit["scope"],
                    subject=limit["subject"],
                    percent=int(used * 100),
                )


def refusal(db, room, agent, worker=None, tokens=0, own=0):
    """Why no further work may start, or nothing. Counts tokens that are still reserved."""
    for limit in limits(db, room, agent, worker):
        over = limit["tokens"] is not None and (
            limit["used_tokens"] + (tokens if limit["scope"] == "mission" else own)
            > limit["tokens"]
        )
        if over or share(limit) >= 1:
            return f"The usage limit of this {limit['scope']} is reached."
    return ""


def remaining(db, room, agent, worker):
    """Dollars that one attempt may still spend, for tools that can stop themselves."""
    left = [
        limit["amount_usd"] - limit["used_usd"]
        for limit in limits(db, room, agent, worker)
        if limit["amount_usd"] is not None
    ]
    return float(max(min(left), Decimal(0))) if left else None


def spending(db, room):
    """Everything for the usage page. No field adds amounts of different kinds."""
    names = [
        "agent",
        "name",
        "runtime",
        "attempts",
        "unreported_attempts",
        "unpriced_attempts",
        "input_tokens",
        "cached_input_tokens",
        "output_tokens",
        "reported_usd",
        "estimated_usd",
    ]
    agents = [
        dict(zip(names, row))
        for row in db.execute(
            """select u.agent,g.name,u.runtime,count(*),count(*) filter (where not u.settled),
              count(*) filter (where u.settled and u.amount_usd is null),
              sum(u.input_tokens)::bigint,sum(u.cached_input_tokens)::bigint,
              sum(u.output_tokens)::bigint,
              sum(u.amount_usd) filter (where u.basis='reported'),
              sum(u.amount_usd) filter (where u.basis='estimated')
            from usage_records u left join agents g on g.room=u.room and g.id=u.agent
            where u.room=%s group by u.agent,g.name,u.runtime order by g.name,u.runtime""",
            (room,),
        )
    ]
    names = [
        "key",
        "basis",
        "provider",
        "starts",
        "ends",
        "tokens",
        "amount_usd",
        "note",
        "actor",
        "created",
        "recorded_reported_usd",
        "recorded_estimated_usd",
        "recorded_unpriced_attempts",
    ]
    # The records of the same days stand beside a statement, for comparison only.
    statements = [
        dict(zip(names, row))
        for row in db.execute(
            """select s.key,s.basis,s.provider,s.starts,s.ends,s.tokens,s.amount_usd,s.note,
              s.actor,s.created,sum(u.amount_usd) filter (where u.basis='reported'),
              sum(u.amount_usd) filter (where u.basis='estimated'),
              count(u.reference) filter (where u.amount_usd is null)
            from provider_statements s left join usage_records u on u.room=s.room
              and (u.created at time zone 'utc')::date between s.starts and s.ends
            where s.room=%s group by s.room,s.key order by s.starts desc,s.created desc limit 100""",
            (room,),
        )
    ]
    totals = {
        f"{basis}_usd": value
        for basis, value in db.execute(
            """select basis,sum(amount_usd) from usage_records where room=%s
              and basis<>'unknown' group by basis
            union all select basis,sum(amount_usd) from provider_statements where room=%s
              group by basis""",
            (room, room),
        )
    }
    return {
        "totals": {
            **dict.fromkeys(
                ("reported_usd", "estimated_usd", "confirmed_usd", "invoiced_usd")
            ),
            **totals,
            "unreported_attempts": sum(item["unreported_attempts"] for item in agents),
            "unpriced_attempts": sum(item["unpriced_attempts"] for item in agents),
        },
        "agents": agents,
        "limits": [
            {**item, "used_percent": int(share(item) * 100)}
            for item in limits(db, room, every=True)
        ],
        "statements": statements,
    }


def routes(access):
    router = APIRouter(prefix="/usage")

    @router.get("/spending")
    def summary(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return spending(db, room)

    @router.put("/limits")
    def set_limit(body: Limit, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            subject = str(body.subject or "")
            table = {
                "agent": ("agents", "id"),
                "worker": ("gateway_workers", "instance"),
            }
            if body.scope in table:
                name, column = table[body.scope]
                if not db.execute(
                    f"select 1 from {name} where room=%s and {column}=%s",
                    (room, body.subject),
                ).fetchone():
                    raise HTTPException(404, f"No such {body.scope}.")
            if body.tokens is None and body.amount_usd is None:
                db.execute(
                    "delete from usage_limits where room=%s and scope=%s and subject=%s",
                    (room, body.scope, subject),
                )
            else:
                db.execute(
                    """insert into usage_limits(room,scope,subject,tokens,amount_usd,warn_percent)
                    values(%s,%s,%s,%s,%s,%s) on conflict(room,scope,subject) do update set
                      tokens=excluded.tokens,amount_usd=excluded.amount_usd,
                      warn_percent=excluded.warn_percent,warned=false,reached=false""",
                    (
                        room,
                        body.scope,
                        subject,
                        body.tokens,
                        body.amount_usd,
                        body.warn_percent,
                    ),
                )
            planning.event(
                db,
                room,
                None,
                actor,
                "usage.limit_changed",
                **body.model_dump(mode="json"),
            )
            return spending(db, room)

    @router.post("/statements", status_code=201)
    def add_statement(body: Statement, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            values = body.model_dump()
            names = list(values)
            added = db.execute(
                f"""insert into provider_statements(room,actor,{",".join(names)})
                values(%s,%s,{",".join(["%s"] * len(names))}) on conflict do nothing
                returning key""",
                (room, actor, *values.values()),
            ).fetchone()
            if added:
                planning.event(
                    db,
                    room,
                    None,
                    actor,
                    "usage.statement_added",
                    **body.model_dump(mode="json"),
                )
            else:
                row = db.execute(
                    f"""select {",".join(names)} from provider_statements
                    where room=%s and key=%s""",
                    (room, body.key),
                ).fetchone()
                if row != tuple(values.values()):
                    raise HTTPException(
                        409, "This key already names a different statement."
                    )
            return spending(db, room)

    return router
