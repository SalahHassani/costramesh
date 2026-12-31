"""One comparable, machine-readable report for every agent run, whatever ran it.

The server builds it from what it stored while the run happened. Nothing here comes from
the agent's own account of its success, and a run that failed or was interrupted has a
report like any other."""

from collections.abc import Iterable
from decimal import Decimal
from statistics import median
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, Query

from agents import agent_runs
from core.work_records import artifacts
from security.access_control import protected

SCHEMA_NAME = "costramesh.run-report"
VERSION = 1
COSTS = ("reported", "estimated", "confirmed", "invoiced", "unknown")
ENDED = {
    "completed": "accepted",
    "failed": "failed",
    "cancelled": "cancelled",
    "verifying": "waiting for a decision",
}
# What a person did because the run could not go on, or not go on well, alone.
HELP = frozenset({"answer", "revise", "resume", "retry", "reconcile", "pause"})


def named(columns, rows):
    return [dict(zip(columns.split(), row, strict=True)) for row in rows]


def attempts(db, room, rid):
    """Every start, also the ones that were lost."""
    found = []
    for number, state, route, receipt, started in db.execute(
        """select step,state,route,receipt,started from agent_run_steps
        where room=%s and run=%s order by step""",
        (room, rid),
    ):
        receipt = receipt or {}
        found.append(
            {
                "attempt": number,
                "state": state,
                "started": started,
                "elapsed_ms": receipt.get("elapsed_ms") or receipt.get("latency_ms"),
                "worker": route.get("worker"),
                "isolation": route.get("isolation"),
                "reason": receipt.get("reason"),
            }
        )
    return found


def spent(db, room, rid):
    """Tokens and money. Amounts from different sources stay in different fields."""
    names = """model basis settled attempts input_tokens cached_input_tokens
        output_tokens amount_usd"""
    rows = named(
        names,
        db.execute(
            """select model,basis,settled,count(*),sum(input_tokens)::bigint,
              sum(cached_input_tokens)::bigint,sum(output_tokens)::bigint,sum(amount_usd)
            from usage_records where room=%s and run=%s group by model,basis,settled""",
            (room, rid),
        ),
    )
    amounts: dict[str, Decimal | None] = dict.fromkeys(COSTS[:4])
    for row in rows:
        if row["basis"] != "unknown":
            amounts[row["basis"]] = (amounts[row["basis"]] or 0) + row["amount_usd"]
    unknown = sum(row["attempts"] for row in rows if row["basis"] == "unknown")
    kinds = [name for name in COSTS[:4] if amounts[name] is not None]
    return {
        "models": sorted({row["model"] for row in rows if row["model"]}),
        "tokens": {
            **{
                name: sum(row[name] for row in rows)
                for name in ("input_tokens", "cached_input_tokens", "output_tokens")
            },
            "attempts_without_report": sum(
                row["attempts"] for row in rows if not row["settled"]
            ),
        },
        "cost": {
            "classes": [*kinds, *(["unknown"] if unknown or not rows else [])],
            **{f"{name}_usd": amounts[name] for name in COSTS[:4]},
            "attempts_of_unknown_cost": unknown,
            # A provider confirms and invoices a period, never one run.
            "note": "Confirmed and invoiced amounts belong to a period. "
            "They stand in /usage/spending, beside the records of the same days.",
        },
    }


def deliverables(db, room, run):
    submission = run["checkpoint"].get("submission") or {}
    return {
        "files": artifacts(db, room, run["id"]),
        "workspace": submission.get("workspace"),
        "evidence": submission.get("evidence", []),
    }


def tests(db, room, run):
    """What the server measured itself. A test that an agent ran is not listed."""
    code = named(
        "check workspace revision digest profile image state ran",
        db.execute(
            """select c.id,c.workspace,c.number,c.digest,c.profile,c.image,c.state,c.created
            from workspace_checks c join workspaces w on w.room=c.room and w.id=c.workspace
            where c.room=%s and w.task=%s and w.agent=%s order by c.created desc limit 20""",
            (room, run["task"], run["agent"]),
        ),
    )
    files = named(
        "check file version profile state ran",
        db.execute(
            """select id,file,version,profile,state,created from artifact_checks
            where room=%s and task=%s order by created desc limit 20""",
            (room, run["task"]),
        ),
    )
    return {"code": code, "files": files}


def reviews(db, room, rid):
    return named(
        "review reviewer verdict confidence resolution resolver at",
        db.execute(
            """select id,reviewer,verdict,confidence,resolution,resolver,created
            from agent_reviews where room=%s and subject_run=%s order by created""",
            (room, rid),
        ),
    )


def history(db, room, run):
    return named(
        "kind actor at payload",
        db.execute(
            """select kind,actor,created,payload from work_events
            where room=%s and task=%s and payload->>'run'=%s order by cursor""",
            (room, run["task"], str(run["id"])),
        ),
    )


def people(events):
    """Each thing that a person did to this run, with the moment."""
    return [
        {
            "action": item["payload"].get("action") or item["kind"].split(".")[-1],
            "by": item["actor"],
            "at": item["at"],
        }
        for item in events
        if item["kind"]
        in (
            "agent.run.decision",
            "agent.tool.approved",
            "agent.tool.rejected",
            "agent.contract.waived",
            "agent.review.waived",
        )
    ]


def outcome(run, acts):
    """How it ended. Submitted is not accepted, and a refused result is not a cancelled run."""
    if run["state"] == "cancelled" and any(
        item["payload"].get("action") == "cancel"
        and item["payload"].get("from") == "verifying"
        for item in acts
    ):
        return "rejected"
    return ENDED.get(run["state"], "unfinished")


def report(db, room, rid):
    run = agent_runs.load(db, room, rid)
    name, config = db.execute(
        "select name,config from agents where room=%s and id=%s", (room, run["agent"])
    ).fetchone()
    mission, revision = db.execute(
        """select r.signing_scope,(select max(v.revision) from primary_mission_versions v
          where v.room=r.id and v.created<=%s) from rooms r where r.id=%s""",
        (run["created"], room),
    ).fetchone()
    tries = attempts(db, room, rid)
    route = db.execute(
        """select route from agent_run_steps where room=%s and run=%s
        order by step desc limit 1""",
        (room, rid),
    ).fetchone()
    route = route[0] if route else {}
    events = history(db, room, run)
    usage = spent(db, room, rid)
    acts = people(events)
    ended = next(
        (
            item["at"]
            for item in reversed(events)
            if item["kind"] == "agent.run." + run["state"] and run["state"] in ENDED
        ),
        None,
    )
    accepted = next((item for item in acts if item["action"] == "accept"), None)
    return {
        "schema": SCHEMA_NAME,
        "version": VERSION,
        "run": rid,
        "agent": {"id": run["agent"], "name": name},
        "runtime": {
            "id": route.get("runtime")
            or ("native" if config["provider"] != "external" else config.get("tool")),
            "version": route.get("version") or None,
            "provider": route.get("provider") or config["provider"],
        },
        "model": {
            "requested": route.get("model") or config.get("model") or None,
            # Providers name an exact version here when they have one.
            "answered": usage.pop("models"),
        },
        "mission": {"id": mission, "revision": revision},
        "task": run["task"],
        "queued": run["created"],
        "started": tries[0]["started"] if tries else None,
        "completed": ended,
        "attempts": {
            "count": len(tries),
            "lost": sum(item["state"] == "interrupted" for item in tries),
            "each": tries,
        },
        **usage,
        "deliverables": deliverables(db, room, run),
        "tests": tests(db, room, run),
        "reviews": reviews(db, room, rid),
        "decision": {
            "accepted": run["state"] == "completed",
            "by": run["checkpoint"].get("reviewer"),
            "at": accepted["at"] if accepted else None,
            "waived": [
                item["kind"] for item in events if item["kind"].endswith(".waived")
            ],
        },
        "human": {
            "actions": acts,
            "interventions": sum(item["action"] in HELP for item in acts),
        },
        "state": run["state"],
        "outcome": outcome(run, events),
        "reason": run["checkpoint"].get("reason") or None,
    }


def kind_of(item):
    """What is compared: the program and the model, not one agent."""
    runtime, model = item["runtime"], item["model"]
    models = model["answered"] or ([model["requested"]] if model["requested"] else [])
    return runtime["id"] or "unknown", ", ".join(models) or "not reported"


def compare(reports: Iterable[dict[str, Any]]):
    """One line for each kind of agent. No line adds amounts of different kinds."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for item in reports:
        groups.setdefault(kind_of(item), []).append(item)
    result = []
    for (runtime, model), mine in sorted(groups.items()):
        ended = [item for item in mine if item["outcome"] != "unfinished"]
        outcomes = {name: 0 for name in (*ENDED.values(), "rejected", "unfinished")}
        for item in mine:
            outcomes[item["outcome"]] += 1
        decided = outcomes["accepted"] + outcomes["rejected"] + outcomes["failed"]
        seconds = [
            sum(step["elapsed_ms"] or 0 for step in item["attempts"]["each"]) / 1000
            for item in ended
        ]
        costs = {}
        for name in ("reported_usd", "estimated_usd"):
            known = [
                item["cost"][name] for item in mine if item["cost"][name] is not None
            ]
            costs[name] = sum(known) if known else None
        result.append(
            {
                "runtime": runtime,
                "model": model,
                "runs": len(mine),
                "outcomes": outcomes,
                "accepted_share": round(outcomes["accepted"] / decided, 3)
                if decided
                else None,
                "median_seconds": round(median(seconds), 1) if seconds else None,
                "retries": sum(max(item["attempts"]["count"] - 1, 0) for item in mine)
                if runtime != "native"
                else None,  # A native attempt is one model step, not a retry.
                "lost_attempts": sum(item["attempts"]["lost"] for item in mine),
                "tokens": sum(
                    item["tokens"]["input_tokens"] + item["tokens"]["output_tokens"]
                    for item in mine
                ),
                **costs,
                "attempts_of_unknown_cost": sum(
                    item["cost"]["attempts_of_unknown_cost"] for item in mine
                ),
                "human_interventions": sum(
                    item["human"]["interventions"] for item in mine
                ),
            }
        )
    return result


def routes(access):
    router = APIRouter(prefix="/evaluation")

    def recent(db, room, agent, limit):
        return [
            report(db, room, rid)
            for (rid,) in db.execute(
                """select id from agent_runs where room=%s and (%s::uuid is null or agent=%s)
                order by created desc,id limit %s""",
                (room, agent, agent, limit),
            ).fetchall()
        ]

    @router.get("/runs")
    def listed(
        authorization: str = Header(),
        agent: UUID | None = None,
        limit: int = Query(default=50, ge=1, le=200),
    ):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return {
                "schema": SCHEMA_NAME,
                "version": VERSION,
                "runs": recent(db, room, agent, limit),
            }

    @router.get("/runs/{rid}")
    def one(rid: UUID, authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return report(db, room, rid)

    @router.get("/compare")
    def compared(
        authorization: str = Header(), limit: int = Query(default=200, ge=1, le=200)
    ):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return compare(recent(db, room, None, limit))

    return router
