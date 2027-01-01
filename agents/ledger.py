"""What work used and what it cost, with the source of every number.

Four kinds of amounts are kept apart and never added together: what a tool reported, what
CostraMesh estimated from the operator's price list, what a provider confirmed and what it
invoiced. An attempt whose usage nobody reported stays visible as unknown.
"""

import json
import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.work_records import event
from security.access_control import protected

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
# One row is one attempt from its reservation to its reconciliation, so both are always
# about the same attempt and nothing has to be matched later.
RESERVATIONS = """
alter table usage_records add column task text, add column provider text not null default '',
 add column reserved_tokens bigint not null default 0 check(reserved_tokens>=0),
 add column reserved_usd numeric(14,6) check(reserved_usd>=0),
 add column estimate text not null default 'none'
   check(estimate in ('none','bound','history','price','guess')),
 add column requests int check(requests>=0), add column most_seconds int,
 add column state text not null default 'settled'
   check(state in ('held','settled','unknown','released')),
 add column closed timestamptz;
update usage_records u set task=r.task,provider=case s.route->>'provider'
    when 'external' then case u.runtime when 'claude-code' then 'anthropic'
      when 'codex' then 'openai' else u.runtime end else coalesce(s.route->>'provider','') end,
  state=case when u.settled then 'settled' when s.state='running' then 'held' else 'unknown' end,
  closed=case when s.state='running' then null else s.started
    +coalesce((s.receipt->>'elapsed_ms')::numeric,(s.receipt->>'latency_ms')::numeric,0)
      *interval '1 millisecond' end
 from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
 where s.room=u.room and s.run=u.run and s.step=u.step;
update usage_records u set provider=coalesce(g.route->>'provider',''),closed=u.created
 from generation_runs g where g.room=u.room and u.reference='reply:'||g.id;
insert into usage_records(room,reference,run,step,agent,task,runtime,provider,model,
  reserved_tokens,estimate,state,created,requests)
 select s.room,'run:'||s.run||':'||s.step,s.run,s.step,r.agent,r.task,'native',
  s.route->>'provider',coalesce(s.route->>'model',''),s.reservation,'bound','held',s.started,1
 from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
 where s.state in ('running','indeterminate') and s.reservation>0 on conflict do nothing;
insert into usage_records(room,reference,agent,runtime,provider,model,reserved_tokens,estimate,
  state,created,requests)
 select room,'reply:'||id,agent,'native',route->>'provider',coalesce(route->>'model',''),
  reserved_tokens,'bound','held',created,1 from generation_runs
 where state in ('queued','running','indeterminate') and reserved_tokens>0 on conflict do nothing;
create index usage_record_held on usage_records(room) where state='held';
create index usage_record_step on usage_records(room,run,step);
create function close_attempt() returns trigger language plpgsql as $$ begin
 if new.state not in ('queued','running','indeterminate') then
  update usage_records set closed=clock_timestamp(),
    state=case when state='held' then 'unknown' else state end
  where room=new.room and closed is null and reference=case tg_table_name
    when 'agent_run_steps' then 'run:'||(to_jsonb(new)->>'run')||':'||(to_jsonb(new)->>'step')
    else 'reply:'||(to_jsonb(new)->>'id') end;
 end if; return null; end $$;
create trigger close_attempt after update of state on agent_run_steps
 for each row when (old.state is distinct from new.state) execute function close_attempt();
create trigger close_attempt after update of state on generation_runs
 for each row when (old.state is distinct from new.state) execute function close_attempt();
alter table usage_limits drop constraint usage_limits_scope_check, drop constraint usage_limits_check,
 add column seconds bigint check(seconds>=0), add column attempts int check(attempts>=0),
 add column requests bigint check(requests>=0),
 add constraint usage_limits_scope_check
   check(scope in ('mission','agent','worker','task','provider')),
 add constraint usage_limits_check
   check(num_nonnulls(tokens,amount_usd,seconds,attempts,requests)>0);
create table usage_policies(
 room bigint not null references rooms on delete cascade, subject text not null,
 unknown_cost text not null check(unknown_cost in ('allow','approve','refuse')),
 actor text not null, changed timestamptz not null default clock_timestamp(),
 primary key(room,subject));
"""
# Every request that leaves the server, one row each. A step can need several, when a model
# refuses and another one is tried. The row is written before the request is sent, so a
# worker that dies leaves it open and the trigger closes it as indeterminate.
CALLS = """
create table model_calls(
 room bigint not null references rooms on delete cascade, reference text not null,
 ordinal int not null check(ordinal>=1), provider text not null, model text not null,
 reason text not null, price_basis text not null check(price_basis in ('price_list','unpriced')),
 reserved_tokens bigint not null, reserved_usd numeric(14,6),
 outcome text not null default 'sent', input_tokens bigint, output_tokens bigint,
 started timestamptz not null default clock_timestamp(), ended timestamptz,
 primary key(room,reference,ordinal));
create or replace function close_attempt() returns trigger language plpgsql as $$
declare attempt text := case tg_table_name
  when 'agent_run_steps' then 'run:'||(to_jsonb(new)->>'run')||':'||(to_jsonb(new)->>'step')
  else 'reply:'||(to_jsonb(new)->>'id') end;
begin
 if new.state not in ('queued','running') then
  update model_calls set ended=clock_timestamp(),outcome='indeterminate'
  where room=new.room and reference=attempt and ended is null;
 end if;
 if new.state not in ('queued','running','indeterminate') then
  update usage_records set closed=clock_timestamp(),
    state=case when state='held' then 'unknown' else state end
  where room=new.room and closed is null and reference=attempt;
  -- Budget was given back, so runs that wait for it may look again at once.
  update agent_runs set checkpoint=checkpoint-'budget_wait'
  where room=new.room and state='ready' and checkpoint ? 'budget_wait';
 end if; return null; end $$;
"""
# What a running attempt may still send is held apart from what was reported, so that two
# leases are never allowed the same remainder.
PERMITS = """alter table usage_records add column
  reserved_requests int not null default 0 check(reserved_requests>=0);"""
# The runtimes that count their own requests and stop at the number they were given.
# CostraMesh counts those of a native agent itself, before each one is sent.
COUNTED = ("a2a",)
MILLION = Decimal(1_000_000)
# Who sends the bill for a command line tool, unless its owner set it up otherwise.
BILLED_BY = {"claude-code": "anthropic", "codex": "openai"}
PROVIDERS = ("openai", "anthropic", "ollama", "a2a", "acp", "mcp")
HISTORY = 20  # Attempts that an estimate looks at.
ENOUGH = 3
SCOPES = ("mission", "agent", "worker", "task", "provider")
Text = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[^\x00]*\S[^\x00]*$")
]
Tokens = Annotated[int, Field(ge=0, le=2**50)]
Amount = Annotated[Decimal, Field(ge=0, le=1_000_000, allow_inf_nan=False)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Limit(Model):
    """Without any number, the limit is removed."""

    scope: Literal["mission", "agent", "worker", "task", "provider"] = "mission"
    subject: Text | None = None
    tokens: Tokens | None = None
    amount_usd: Amount | None = None
    seconds: int | None = Field(default=None, ge=0, le=2**40)
    attempts: int | None = Field(default=None, ge=0, le=1_000_000)
    requests: int | None = Field(default=None, ge=0, le=2**40)
    warn_percent: int = Field(default=80, ge=1, le=100)

    @model_validator(mode="after")
    def check_subject(self):
        if (self.scope == "mission") != (self.subject is None):
            raise ValueError("Name what is limited, and nothing for the mission.")
        if self.scope in ("agent", "worker"):
            self.subject = str(UUID(self.subject))
        if self.scope == "provider" and self.subject not in PROVIDERS:
            raise ValueError("Name one of the providers: " + ", ".join(PROVIDERS))
        return self


class Policy(Model):
    """What happens with an agent whose cost nobody can tell."""

    agent: UUID | None = None
    unknown_cost: Literal["allow", "approve", "refuse"] | None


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


def provider_of(provider, runtime):
    return BILLED_BY.get(runtime, runtime) if provider == "external" else provider


def begin(db, room, held, *, reference, run=None, step=None, lease=None, requests=None):
    """Write the reservation down in the transaction that starts the attempt."""
    db.execute(
        """insert into usage_records(room,reference,run,step,agent,worker,lease,runtime,task,
          provider,model,reserved_tokens,reserved_usd,estimate,most_seconds,requests,
          reserved_requests,state)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'held')""",
        (
            room,
            reference,
            run,
            step,
            held.agent,
            held.worker,
            lease,
            held.runtime,
            held.task,
            held.provider,
            held.model,
            held.tokens,
            held.amount,
            held.estimate,
            held.seconds,
            requests,
            held.requests or 0 if held.runtime in COUNTED else 0,
        ),
    )


def settle(db, room, agent, lease, values):
    """Complete an attempt once. A repeated or later report changes nothing."""
    model, tokens, cached, output, amount, basis = figures(values)
    if values.get("requests") is not None:
        db.execute(
            """update usage_records set requests=%s
            where room=%s and agent=%s and lease=%s and requests is null""",
            (values["requests"], room, agent, lease),
        )
    if not tokens and not output and amount is None:
        return False
    row = db.execute(
        """update usage_records set model=%s,input_tokens=%s,cached_input_tokens=%s,
        output_tokens=%s,amount_usd=%s,basis=%s,settled=true,state='settled'
        where room=%s and agent=%s and lease=%s and not settled
        returning worker,task,provider""",
        (model, tokens, cached, output, amount, basis, room, agent, lease),
    ).fetchone()
    if row:
        notice(db, room, agent, *row)
    return bool(row)


def unused(db, room, reference):
    """Nothing was used. Requests that were sent and refused still count as requests."""
    db.execute(
        """update usage_records set state='released',settled=true,
          requests=(select count(*) from model_calls c
            where c.room=usage_records.room and c.reference=usage_records.reference),
          closed=coalesce(closed,clock_timestamp())
        where room=%s and reference=%s and not settled""",
        (room, reference),
    )


def sending(db, room, reference, ordinal, call, *, approved=False):
    """Check one request against the budgets as they are now, and write it down.

    The caller holds the sandbox lock and commits before the request leaves. `call` names
    provider, model, reason, the tokens it may use and how many of them are output."""
    held = db.execute(
        """select agent,task,requests,reserved_tokens,reserved_usd from usage_records
        where room=%s and reference=%s and state='held'""",
        (room, reference),
    ).fetchone()
    agent, task, _, own_tokens, own_usd = held or (None, None, None, 0, None)
    provider, model, tokens = call["provider"], call["model"], call["tokens"]
    output = min(call["output"], tokens)
    price = estimate(model, tokens - output, 0, output) if tokens else None
    if held:
        if (
            unknown_cost(provider, "native", model, False)
            and (rule := policy(db, room, agent)) != "allow"
            and not (rule == "approve" and approved)
        ):
            raise Refused(f"The cost of {model} is unknown, and that is not allowed.")
        for limit in limits(db, room, agent, None, task, provider):
            name = f"this {limit['scope']}"
            if (
                limit["requests"] is not None
                # The record already counts one request for this step.
                and limit["used_requests"]
                + limit["held_requests"]
                - (held[2] or 0)
                + ordinal
                > limit["requests"]
            ):
                raise Refused(f"The request limit of {name} is reached.")
            if limit["tokens"] is not None and (
                limit["used_tokens"] + limit["held_tokens"] - own_tokens + tokens
                > limit["tokens"]
            ):
                raise Refused(f"The token limit of {name} has no room for {model}.")
            if (
                limit["amount_usd"] is not None
                and price is not None
                and limit["used_usd"] + limit["held_usd"] - (own_usd or 0) + price
                > limit["amount_usd"]
            ):
                raise Refused(f"The dollar limit of {name} has no room for {model}.")
        db.execute(
            """update usage_records set model=%s,requests=%s,reserved_usd=%s
            where room=%s and reference=%s""",
            (model, ordinal, price, room, reference),
        )
    db.execute(
        """insert into model_calls(room,reference,ordinal,provider,model,reason,
          price_basis,reserved_tokens,reserved_usd) values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            reference,
            ordinal,
            provider,
            model,
            call["reason"],
            "unpriced" if price is None else "price_list",
            tokens,
            price,
        ),
    )


def answered(db, room, reference, ordinal, outcome, receipt):
    """How one request ended. Only the first report of it counts."""
    db.execute(
        """update model_calls set ended=clock_timestamp(),outcome=%s,input_tokens=%s,
          output_tokens=%s where room=%s and reference=%s and ordinal=%s and ended is null""",
        (
            outcome,
            receipt.get("input_tokens"),
            receipt.get("output_tokens"),
            room,
            reference,
            ordinal,
        ),
    )


def complete(db, room, reference, agent, route, run, step, values):
    """Close the reservation of a native call, or write a record where none was made."""
    model, tokens, cached, output, amount, basis = values
    task = db.execute(
        "select task from agent_runs where room=%s and id=%s", (room, run)
    ).fetchone()
    row = db.execute(
        """insert into usage_records(room,reference,run,step,agent,runtime,task,provider,model,
          input_tokens,cached_input_tokens,output_tokens,amount_usd,basis,settled,requests,
          state,closed)
        values(%s,%s,%s,%s,%s,'native',%s,%s,%s,%s,%s,%s,%s,%s,true,1,'settled',
          clock_timestamp())
        on conflict(room,reference) do update set model=excluded.model,
          input_tokens=excluded.input_tokens,cached_input_tokens=excluded.cached_input_tokens,
          output_tokens=excluded.output_tokens,amount_usd=excluded.amount_usd,
          basis=excluded.basis,settled=true,state='settled',
          closed=coalesce(usage_records.closed,excluded.closed)
        where not usage_records.settled returning worker,task,provider""",
        (
            room,
            reference,
            run,
            step,
            agent,
            task[0] if task else None,
            route.get("provider") or "",
            model,
            tokens,
            cached,
            output,
            amount,
            basis,
        ),
    ).fetchone()
    if row:
        notice(db, room, agent, *row)


def record(db, room, reference, agent, values, route, run=None, step=None):
    """A finished model call of a native agent. Its tokens come from the provider."""
    if "input_tokens" in values:
        found = figures(values, route.get("model") or "")
        complete(db, room, reference, agent, route, run, step, found)
    elif values.get("usage") == "not reported":
        # An answer came without a count, so it stays visible as unknown, not as nothing.
        # An unknown outcome is different: it keeps its hold until a person settles it.
        db.execute(
            """update usage_records set state='unknown',
              closed=coalesce(closed,clock_timestamp())
            where room=%s and reference=%s and state='held' and not settled""",
            (room, reference),
        )


def reconcile(db, room, reference, agent, tokens, route, run=None, step=None):
    """A person looked the total up. Which part was output is not known, so no price."""
    found = (route.get("model") or "", tokens, 0, 0, None, "unknown")
    complete(db, room, reference, agent, route, run, step, found)


LIMITS = """select l.scope,l.subject,l.tokens,l.amount_usd,l.seconds,l.attempts,l.requests,
    l.warn_percent,l.warned,l.reached,
    coalesce(sum(u.input_tokens+u.output_tokens),0)::bigint,
    coalesce(sum(u.amount_usd) filter (where u.basis='reported'),0),
    coalesce(sum(u.amount_usd) filter (where u.basis='estimated'),0),
    coalesce(sum(u.reserved_tokens) filter (where u.state='held'),0)::bigint,
    coalesce(sum(u.reserved_usd) filter (where u.state='held'),0),
    count(u.reference) filter (where u.amount_usd is null and u.state<>'released'),
    count(u.reference) filter (where u.state='unknown'),
    count(u.reference) filter (where u.state<>'released'),
    coalesce(sum(coalesce(u.requests,
      case when u.state='unknown' then u.reserved_requests else 0 end)),0)::bigint,
    coalesce(sum(extract(epoch from coalesce(u.closed,clock_timestamp())-u.created))
      filter (where u.state<>'released'),0)::bigint,
    coalesce(sum(u.reserved_requests)
      filter (where u.state='held' and u.requests is null),0)::bigint,
    coalesce(sum(greatest(u.most_seconds-extract(epoch from clock_timestamp()-u.created),0))
      filter (where u.state='held'),0)::bigint
  from usage_limits l left join usage_records u on u.room=l.room and (l.scope='mission'
    or (l.scope='agent' and u.agent::text=l.subject)
    or (l.scope='worker' and u.worker::text=l.subject)
    or (l.scope='task' and u.task=l.subject)
    or (l.scope='provider' and u.provider=l.subject))
  where l.room=%s and (%s or l.scope='mission' or (l.scope='agent' and l.subject=%s)
    or (l.scope='worker' and l.subject=%s) or (l.scope='task' and l.subject=%s)
    or (l.scope='provider' and l.subject=%s))
  group by l.room,l.scope,l.subject order by l.scope,l.subject"""


def limits(db, room, agent=None, worker=None, task=None, provider=None, *, every=False):
    """The limits that apply, with what counts against them.

    Reported and estimated amounts stay in two fields. A limit counts both, because an
    attempt has only one of them."""
    names = [
        "scope",
        "subject",
        "tokens",
        "amount_usd",
        "seconds",
        "attempts",
        "requests",
        "warn_percent",
        "warned",
        "reached",
        "used_tokens",
        "reported_usd",
        "estimated_usd",
        "held_tokens",
        "held_usd",
        "unpriced_attempts",
        "unknown_attempts",
        "used_attempts",
        "used_requests",
        "used_seconds",
        "held_requests",
        "held_seconds",
    ]
    found = [
        dict(zip(names, row, strict=True))
        for row in db.execute(
            LIMITS, (room, every, str(agent), str(worker), str(task), str(provider))
        )
    ]
    for item in found:
        item["used_usd"] = item["reported_usd"] + item["estimated_usd"]
    return found


MEASURES = (
    ("used_tokens", "tokens"),
    ("used_usd", "amount_usd"),
    ("used_seconds", "seconds"),
    ("used_attempts", "attempts"),
    ("used_requests", "requests"),
)


def share(limit):
    """How much of a limit is used, by its fullest part."""
    return max(
        Decimal(limit[used]) / Decimal(limit[most]) if limit[most] else Decimal(1)
        for used, most in MEASURES
        if limit[most] is not None
    )


def notice(db, room, agent, worker=None, task=None, provider=None):
    """Tell the mission once when a limit is near, and once when it is reached."""
    for limit in limits(db, room, agent, worker, task, provider):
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
                event(
                    db,
                    room,
                    None,
                    "system:usage",
                    kind,
                    scope=limit["scope"],
                    subject=limit["subject"],
                    percent=int(used * 100),
                )


@dataclass
class Attempt:
    """What one attempt may use. Nothing is held until it is written down."""

    agent: UUID
    runtime: str
    provider: str
    model: str = ""
    worker: UUID | None = None
    task: str | None = None
    # A tool that stops at an amount gets as much as it may need, and that is reserved.
    stops_itself: bool = False
    tokens: int = 0
    amount: Decimal | None = None
    left: Decimal | None = None  # Dollars that no other attempt has reserved.
    estimate: str = "none"
    seconds: int | None = None
    requests: int | None = None


class Refused(Exception):
    """No attempt may start. Waiting means that a running attempt may free the budget."""

    def __init__(self, reason, waiting=False):
        super().__init__(reason)
        self.waiting = waiting


def guesses():
    """What an attempt is taken to need before there is any history of it."""
    tokens = os.getenv("MESH_ATTEMPT_TOKENS") or "50000"
    amount = os.getenv("MESH_ATTEMPT_USD") or "5"
    try:
        if int(tokens) > 0 and 0 < Decimal(amount) < 1_000_000:
            return int(tokens), Decimal(amount)
    except (ValueError, ArithmeticError):
        pass
    raise ValueError("MESH_ATTEMPT_TOKENS and MESH_ATTEMPT_USD must be positive.")


def forecast(db, room, want):
    """The least and the most that the attempt is expected to use, and why.

    Nine of ten earlier attempts of this agent stayed below the figure from history."""
    count, tokens, amount = db.execute(
        """select count(*),percentile_disc(0.9) within group (order by tokens),
          percentile_disc(0.9) within group (order by amount_usd)
        from (select input_tokens+output_tokens as tokens,amount_usd from usage_records
          where room=%s and agent=%s and runtime=%s and state='settled'
            and input_tokens+output_tokens>0 order by created desc limit %s) recent""",
        (room, want.agent, want.runtime, HISTORY),
    ).fetchone()
    guess, most = guesses()
    if count >= ENOUGH:
        want.estimate = "history"
        least_tokens = tokens
    else:
        want.estimate, tokens, least_tokens, amount = "guess", guess, 1, None
        priced = estimate(want.model, tokens * 4 // 5, 0, tokens // 5)
        if priced is not None and not want.stops_itself:
            want.estimate = "price"
            amount = priced
    least = amount if want.estimate == "history" and amount is not None else Decimal(0)
    if want.stops_itself:
        amount = max(3 * (amount or 0), most)
    elif want.estimate == "guess":
        amount = most
    return (least_tokens, tokens), (least, amount)


def reserve(db, room, want, *, bound=None):
    """Hold what one attempt may use, in every budget above it at once, or refuse.

    The caller holds the sandbox lock until the reservation is stored. Two attempts can
    therefore never be promised the same remainder. A bound is an exact upper limit."""
    applied = limits(db, room, want.agent, want.worker, want.task, want.provider)
    if bound is not None:
        want.estimate = "bound" if bound[0] else "none"
        tokens, amount = (bound[0], bound[0]), (bound[1] or Decimal(0), bound[1])
    else:
        tokens, amount = forecast(db, room, want)
    want.tokens, want.amount = tokens[1], amount[1]
    for limit in applied:
        name = f"this {limit['scope']}"
        if share(limit) >= 1:
            raise Refused(f"The usage limit of {name} is reached.")
        for field, need, unit in (
            ("tokens", tokens[0], "tokens"),
            ("amount_usd", amount[0], "US dollars"),
        ):
            if limit[field] is None:
                continue
            used, held = (
                ("used_tokens", "held_tokens")
                if field == "tokens"
                else ("used_usd", "held_usd")
            )
            left = limit[field] - limit[used]
            free = left - limit[held]
            if need > left:
                raise Refused(
                    f"This attempt may need {need} {unit}, and the usage limit of {name} "
                    f"has {left} left."
                )
            if free <= 0 or need > free:
                raise Refused(
                    f"The rest of the usage limit of {name} is reserved for work in "
                    "progress.",
                    waiting=True,
                )
            if field == "tokens":
                want.tokens = min(want.tokens, free)
            else:
                want.left = free if want.left is None else min(want.left, free)
                if want.amount is not None:
                    want.amount = min(want.amount, free)
        # Seconds are the added time of all workers, not time on the clock.
        for field, used, held, counted in (
            ("seconds", "used_seconds", "held_seconds", True),
            (
                "requests",
                "used_requests",
                "held_requests",
                want.runtime in (*COUNTED, "native"),
            ),
        ):
            if limit[field] is None:
                continue
            free = limit[field] - limit[used] - (limit[held] if counted else 0)
            if free <= 0:
                raise Refused(
                    f"The {field} of the usage limit of {name} are reserved for work in "
                    "progress.",
                    waiting=True,
                )
            # Each start takes a fair part, so that the next agent can start too.
            part = fair(db, room, field, free, limit["scope"])
            most = getattr(want, field)
            setattr(want, field, part if most is None else min(part, most))
    if want.estimate == "guess" and want.left is None:
        want.amount = None  # Without a limit in dollars a guess would only mislead.
    return want


# A part smaller than this is of no use. The last one may be smaller.
USEFUL = {"seconds": 120, "requests": 3}


def fair(db, room, field, free, scope="mission"):
    """What is left, divided by the agents that wait to start or the free places of all
    connected workers, this one included. An idle agent can then start later too.
    A limit of one agent, worker or task keeps no part for others."""
    waiting = db.execute(
        """select greatest(
          (select count(distinct agent) from agent_runs where room=%s and state='ready'),
          (select coalesce(sum(greatest(w.slots-(select count(*) from agent_runs x
              where x.room=w.room and x.agent=w.agent and x.state='running'
                and x.checkpoint->>'worker'=w.instance::text),0)),0)
            from gateway_workers w join agents g on g.room=w.room and g.id=w.agent
            where w.room=%s and not g.paused
              and %s and w.heartbeat>clock_timestamp()-interval '45 seconds'))""",
        (room, room, scope in ("mission", "provider")),
    ).fetchone()[0]
    return min(free, max(free // max(waiting, 1), USEFUL[field]))


def wants_more(db, room, lease):
    return db.execute(
        """select 1 from usage_records where room=%s and lease=%s and state='held'
        and clock_timestamp()>created+most_seconds*0.7*interval '1 second'""",
        (room, lease),
    ).fetchone()


def extend(db, room, lease):
    """Give a running attempt more time. The new total, or nothing. The caller holds the
    sandbox lock, so no part is promised twice."""
    row = db.execute(
        """select agent,worker,task,provider,most_seconds from usage_records
        where room=%s and lease=%s and state='held'""",
        (room, lease),
    ).fetchone()
    if not row or row[4] is None:
        return None
    parts = [
        fair(
            db,
            room,
            "seconds",
            limit["seconds"] - limit["used_seconds"] - limit["held_seconds"],
            limit["scope"],
        )
        for limit in limits(db, room, *row[:4])
        if limit["seconds"] is not None
    ]
    more = min(parts, default=0)
    if more <= 0:
        return None
    total = row[4] + int(more)
    db.execute(
        "update usage_records set most_seconds=%s where room=%s and lease=%s",
        (total, room, lease),
    )
    return total


def full(db, room, worker):
    """Whether this worker's own limit is used up. Its runs stay for other workers."""
    return any(
        limit["scope"] == "worker" and share(limit) >= 1
        for limit in limits(db, room, None, worker)
    )


def unknown_cost(provider, runtime, model, reports_cost):
    """Whether nobody could say afterwards what an attempt cost."""
    if reports_cost or provider in ("deterministic", "ollama"):
        return False  # Work on the operator's own computer sends no bill.
    return not prices().get(model)


def policy(db, room, agent):
    """The rule for unknown cost: the agent's own one, or that of the sandbox."""
    row = db.execute(
        """select unknown_cost from usage_policies where room=%s and subject in ('',%s)
        order by subject desc limit 1""",
        (room, str(agent)),
    ).fetchone()
    return row[0] if row else "allow"


def attempts(db, room, state=None, limit=100):
    """The history of every reservation, newest first."""
    names = [
        "reference",
        "run",
        "step",
        "agent",
        "worker",
        "task",
        "runtime",
        "provider",
        "model",
        "state",
        "estimate",
        "reserved_tokens",
        "reserved_usd",
        "most_seconds",
        "used_tokens",
        "amount_usd",
        "basis",
        "requests",
        "started",
        "closed",
    ]
    found = [
        dict(zip(names, row, strict=True))
        for row in db.execute(
            """select reference,run,step,agent,worker,task,runtime,provider,model,state,
              estimate,reserved_tokens,reserved_usd,most_seconds,input_tokens+output_tokens,
              amount_usd,basis,requests,created,closed from usage_records
            where room=%s and (%s::text is null or state=%s)
            order by created desc,reference limit %s""",
            (room, state, state, limit),
        )
    ]
    calls: dict[str, list] = {}
    fields = ["ordinal", "model", "reason", "price_basis", "reserved_usd", "outcome"]
    fields += ["input_tokens", "output_tokens", "started", "ended"]
    for reference, *values in db.execute(
        f"""select reference,{",".join(fields)} from model_calls
        where room=%s and reference=any(%s) order by reference,ordinal""",
        (room, [item["reference"] for item in found]),
    ):
        calls.setdefault(reference, []).append(dict(zip(fields, values, strict=True)))
    return [{**item, "calls": calls.get(item["reference"], [])} for item in found]


NOTE = (
    "Limits here decide whether CostraMesh starts more work. They are not a ceiling for "
    "the provider's invoice. Set a spending limit at the provider for that. "
    "Only A2A agents count and stop at a number of requests; command line tools "
    "do not report theirs. Seconds are the added time of all workers."
)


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
            """select u.agent,g.name,u.runtime,count(*) filter (where u.state<>'released'),
              count(*) filter (where not u.settled),
              count(*) filter (where u.state='settled' and u.amount_usd is null),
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
              count(u.reference) filter (where u.amount_usd is null and u.state<>'released')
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
        "reserved": dict(
            zip(
                ("attempts", "tokens", "amount_usd"),
                db.execute(
                    """select count(*),coalesce(sum(reserved_tokens),0)::bigint,
                      sum(reserved_usd) from usage_records where room=%s and state='held'""",
                    (room,),
                ).fetchone(),
                strict=True,
            )
        ),
        "unknown_cost": {
            subject or "sandbox": rule
            for subject, rule in db.execute(
                "select subject,unknown_cost from usage_policies where room=%s", (room,)
            )
        },
        "note": NOTE,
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
            subject = body.subject or ""
            table = {
                "agent": ("agents", "id"),
                "worker": ("gateway_workers", "instance"),
                "task": ("work_tasks", "key"),
            }
            if body.scope in table:
                name, column = table[body.scope]
                if not db.execute(
                    f"select 1 from {name} where room=%s and {column}=%s",
                    (room, body.subject),
                ).fetchone():
                    raise HTTPException(404, f"No such {body.scope}.")
            if all(getattr(body, most) is None for _, most in MEASURES):
                db.execute(
                    "delete from usage_limits where room=%s and scope=%s and subject=%s",
                    (room, body.scope, subject),
                )
            else:
                db.execute(
                    """insert into usage_limits(room,scope,subject,tokens,amount_usd,seconds,
                      attempts,requests,warn_percent)
                    values(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    on conflict(room,scope,subject) do update set
                      tokens=excluded.tokens,amount_usd=excluded.amount_usd,
                      seconds=excluded.seconds,attempts=excluded.attempts,
                      requests=excluded.requests,
                      warn_percent=excluded.warn_percent,warned=false,reached=false""",
                    (
                        room,
                        body.scope,
                        subject,
                        body.tokens,
                        body.amount_usd,
                        body.seconds,
                        body.attempts,
                        body.requests,
                        body.warn_percent,
                    ),
                )
            event(
                db,
                room,
                None,
                actor,
                "usage.limit_changed",
                **body.model_dump(mode="json"),
            )
            return spending(db, room)

    @router.put("/policy")
    def set_policy(body: Policy, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            subject = str(body.agent or "")
            if (
                body.agent
                and not db.execute(
                    "select 1 from agents where room=%s and id=%s", (room, body.agent)
                ).fetchone()
            ):
                raise HTTPException(404, "No such agent.")
            if body.unknown_cost is None:
                db.execute(
                    "delete from usage_policies where room=%s and subject=%s",
                    (room, subject),
                )
            else:
                db.execute(
                    """insert into usage_policies(room,subject,unknown_cost,actor)
                    values(%s,%s,%s,%s) on conflict(room,subject) do update set
                      unknown_cost=excluded.unknown_cost,actor=excluded.actor,
                      changed=clock_timestamp()""",
                    (room, subject, body.unknown_cost, actor),
                )
            event(
                db,
                room,
                None,
                actor,
                "usage.policy_changed",
                **body.model_dump(mode="json"),
            )
            return spending(db, room)

    @router.get("/attempts")
    def history(
        authorization: str = Header(),
        state: Literal["held", "settled", "unknown", "released"] | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return attempts(db, room, state, limit)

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
                event(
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
