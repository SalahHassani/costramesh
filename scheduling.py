"""Who should get a task, from what earlier runs in this sandbox measured.

A run counts as good only when somebody accepted it. An agent with few runs gets no
measured time or cost, and when nobody has enough runs, history changes nothing."""

from decimal import Decimal
from statistics import median
from typing import Literal

Goal = Literal["balanced", "quality", "fast", "economy"]
# Risk of failure, time and cost. Current work counts the same for every goal.
WEIGHTS = {
    "balanced": (0.5, 0.2, 0.2),
    "quality": (0.8, 0.05, 0.05),
    "fast": (0.3, 0.6, 0.0),
    "economy": (0.3, 0.0, 0.6),
}
BUSY = 0.3
ENOUGH = 5
DAYS = 90
RUNS = 2000


def history(db, room):
    """Runs that ended with a decision, by agent. Cancelled work says nothing."""
    found: dict[str, list] = {}
    for row in db.execute(
        """with ended as (
            select r.id,r.agent,r.state,r.checkpoint,a.revision=r.agent_revision as current,
              t.body->'capabilities' as skills
            from agent_runs r join agents a on a.room=r.room and a.id=r.agent
            join work_tasks t on t.room=r.room and t.key=r.task
            where r.room=%s and r.created>clock_timestamp()-%s*interval '1 day'
              and (r.state='failed' or (r.state='completed' and r.checkpoint ? 'reviewer'))
            order by r.created desc limit %s)
        select e.agent,e.state='completed',e.checkpoint->>'lost'='true',e.current,e.skills,
          s.elapsed,s.rounds,u.cost,u.tokens from ended e
        left join (select run,sum((receipt->>'elapsed_ms')::numeric) as elapsed,
            count(*) as rounds from agent_run_steps where room=%s group by run) s on s.run=e.id
        left join (select run,case when bool_and(amount_usd is not null)
            then sum(amount_usd) end as cost,sum(input_tokens+output_tokens) as tokens
            from usage_records where room=%s and run is not null group by run) u
          on u.run=e.id""",
        (room, DAYS, RUNS, room, room),
    ):
        found.setdefault(str(row[0]), []).append(
            {
                "accepted": row[1],
                "lost": not row[1] and bool(row[2]),
                "current": row[3],
                "skills": set(row[4] or []),
                "seconds": float(row[5]) / 1000 if row[5] is not None else None,
                "steps": row[6],
                "cost": row[7],
                "tokens": row[8],
            }
        )
    return found


def record(runs, skills=None):
    """What the runs of one agent say about a task with these skills."""
    good = total = 0.0
    for run in runs:
        weight = 1.0 if run["current"] else 0.5
        if skills is not None and not (
            run["skills"] & skills or (not run["skills"] and not skills)
        ):
            weight /= 2
        total += weight
        good += weight * run["accepted"]
    enough = total >= ENOUGH
    times = [run["seconds"] for run in runs if run["seconds"] is not None]
    costs = [run["cost"] for run in runs if run["cost"] is not None]
    return {
        "runs": len(runs),
        "accepted": sum(run["accepted"] for run in runs),
        "lost": sum(run["lost"] for run in runs),
        "weight": round(total, 2),
        "enough": enough,
        # One imagined success and failure keep a single lucky run from looking certain.
        "chance": round((good + 1) / (total + 2), 3),
        "seconds": round(median(times), 1) if enough and times else None,
        # A cost that is known for some runs only would favour whoever hides it.
        "cost_usd": Decimal(median(costs))
        if enough and len(costs) == len(runs)
        else None,
    }


def behind(value, best):
    """0 for the best known value, close to 1 for a much worse one, 0.5 when unknown."""
    if value is None or best is None:
        return 0.5
    return 1 - float(best / value) if value else 0.0


def words(item):
    seen = item["record"]
    if not seen["enough"]:
        return f"{seen['runs']} finished runs, too few to judge."
    text = f"{seen['accepted']} of {seen['runs']} runs accepted"
    if seen["seconds"] is not None:
        text += f", about {max(1, round(seen['seconds'] / 60))} min of work"
    if seen["cost_usd"] is not None:
        text += f", about ${seen['cost_usd']:.2f}"
    if seen["lost"]:
        text += f", worker lost {seen['lost']} times"
    return text + "."


def rank(options, task, runs, goal: Goal = "balanced"):
    """Order agents that may take the task. This never adds one that may not."""
    skills = set(task.get("capabilities") or [])
    for item in options:
        item["record"] = record(runs.get(str(item["agent"]), []), skills)
        item["reason"] = words(item)
    measured = any(item["record"]["enough"] for item in options)

    def expected(item, name):
        # Failed work is paid for too, so this is the price of one accepted result.
        value = item["record"][name]
        return None if value is None else float(value) / item["record"]["chance"]

    lowest = {
        name: min(
            (v for item in options if (v := expected(item, name)) is not None),
            default=None,
        )
        for name in ("seconds", "cost_usd")
    }
    risk, time, money = WEIGHTS[goal]
    for item in options:
        busy = item["active_runs"] / max(item["slots"], 1)
        item["score"] = (
            round(
                risk * (1 - item["record"]["chance"])
                + time * behind(expected(item, "seconds"), lowest["seconds"])
                + money * behind(expected(item, "cost_usd"), lowest["cost_usd"])
                + BUSY * busy,
                4,
            )
            if measured
            else None
        )
    return sorted(
        options,
        key=lambda item: (
            not item["online"],
            # Someone who is free now goes before someone whose places are all taken.
            measured and item["active_runs"] >= max(item["slots"], 1),
            item["score"] or 0,
            item["active_runs"] / max(item["slots"], 1),
            -item["completed_runs"],
            str(item["agent"]),
        ),
    )
