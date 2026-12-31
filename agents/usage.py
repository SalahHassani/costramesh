"""Local token allowances and reconciliation using observed provider usage."""

from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from agents import ledger
from security.access_control import protected

DEFAULT_LIMIT = 100_000
# One model step ends after this time, so it never needs to hold more of a time limit.
STEP_SECONDS = 150
SCHEMA = """
create table room_usage_budgets(
 room bigint primary key references rooms on delete cascade, tokens int not null check(tokens>=0));
alter table generation_runs add column reserved_tokens int not null default 0;
alter table generation_runs add column charged_tokens int;
update generation_runs set charged_tokens=(receipt->>'input_tokens')::int+
  (receipt->>'output_tokens')::int where receipt ? 'input_tokens' and receipt ? 'output_tokens';
update generation_runs set state='indeterminate',reserved_tokens=100000
 where state in ('running','indeterminate') and route->>'provider'<>'deterministic';
"""


class Busy(HTTPException):
    """The budget is only held by work in progress, so waiting may be enough."""

    def __init__(self, detail):
        super().__init__(409, detail)


class Allowance(BaseModel):
    tokens: int = Field(ge=0, le=10_000_000)


def totals(db, room, agent=None):
    held, used, pending = db.execute(
        """select coalesce(sum(reserved) filter (where state in ('running','queued','indeterminate')),0),
            coalesce(sum(charged),0),count(*) filter (where state='indeterminate')
        from (
            select reserved_tokens as reserved,charged_tokens as charged,state,agent
            from generation_runs where room=%s
            union all
            select s.reservation,s.charged,s.state,r.agent from agent_run_steps s
            join agent_runs r on r.room=s.room and r.id=s.run where s.room=%s
        ) spending where %s::uuid is null or agent=%s""",
        (room, room, agent, agent),
    ).fetchone()
    return int(held), int(used), pending


def limit(db, room):
    row = db.execute(
        "select tokens from room_usage_budgets where room=%s", (room,)
    ).fetchone()
    return row[0] if row else DEFAULT_LIMIT


def reserve(db, room, agent, amount, agent_limit, route, output=0, task=None):
    """Check one model call against every budget. The caller stores what comes back."""
    held, used, _ = totals(db, room)
    personal_held, personal_used, _ = totals(db, room, agent)
    if amount:
        for name, taken, spent, most in (
            ("sandbox", held, used, limit(db, room)),
            ("agent", personal_held, personal_used, agent_limit),
        ):
            if spent + amount > most:
                raise HTTPException(
                    409,
                    f"The model request would exceed the local token allowance of this {name}.",
                )
            if spent + taken + amount > most:
                raise Busy(
                    f"The local token allowance of this {name} is held by work in progress."
                )
    want = ledger.Attempt(
        agent,
        "native",
        route["provider"],
        route.get("model") or "",
        task=task,
        seconds=STEP_SECONDS,
    )
    price = ledger.estimate(want.model, amount - output, 0, output) if amount else None
    try:
        return ledger.reserve(db, room, want, bound=(amount, price))
    except ledger.Refused as error:
        if error.waiting:
            raise Busy(str(error)) from error
        raise HTTPException(409, str(error)) from error


def report(db, room):
    held, used, pending = totals(db, room)
    ceiling = limit(db, room)
    return {
        "token_limit": ceiling,
        "reserved_tokens": held,
        "charged_tokens": used,
        "remaining_tokens": max(0, ceiling - held - used),
        "indeterminate_runs": pending,
    }


def routes(access):
    router = APIRouter(prefix="/usage")

    @router.get("")
    def summary(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return report(db, room)

    @router.put("/budget")
    def set_budget(body: Allowance, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            db.execute(
                """insert into room_usage_budgets values(%s,%s)
                on conflict(room) do update set tokens=excluded.tokens""",
                (room, body.tokens),
            )
            return report(db, room)

    @router.post("/runs/{rid}/reconcile")
    def reconcile(rid: UUID, body: Allowance, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            row = db.execute(
                """update generation_runs set state='reconciled',charged_tokens=%s
                where room=%s and id=%s and state='indeterminate' returning agent,route""",
                (body.tokens, room, rid),
            ).fetchone()
            if not row:
                raise HTTPException(409, "No indeterminate run found.")
            ledger.reconcile(db, room, f"reply:{rid}", row[0], body.tokens, row[1])
            return report(db, room)

    return router
