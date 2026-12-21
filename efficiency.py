"""Reproducible routing experiment. No network or provider charges."""

from time import perf_counter_ns
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Route = Literal["direct", "single", "team", "adaptive"]


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    route: Route = "direct"
    budget: int = Field(default=20, ge=0, le=100)
    cache: bool = False
    escalate: bool = False


# Inventory in two independent stores. Answers are held out of route selection.
STOCK = ({"seed": 9, "pot": 5, "tray": 4}, {"seed": 3, "pot": 1, "tray": 2})
CASES = (
    ("seed", 9),
    ("pot", 5),
    ("pot+tray", 9),
    ("seed+pot", 14),
    ("all:tray", 6),
    ("all:seed+pot", 18),
    ("seed", 9),
    ("pot+tray", 9),
)
COST = {"direct": 1, "single": 2, "team": 4}
ORDER = list(COST)


def execute(route, query):
    both = query.startswith("all:")
    items = query.removeprefix("all:").split("+")
    if route == "direct" and len(items) > 1 or route != "team" and both:
        return None

    def subtotal(store):
        return sum(store[item] for item in items)

    if route == "team":
        totals = list(map(subtotal, STOCK))
        return sum(totals) if both else totals[0]
    return subtotal(STOCK[0])


def evaluate(options: Options):
    start = perf_counter_ns()
    rows = []
    cache: dict[str, int] = {}
    spent = retries = accepted = hits = 0
    for query, expected in CASES:
        started = perf_counter_ns()
        route = options.route
        if route == "adaptive":
            route = (
                "team"
                if query.startswith("all:")
                else "single"
                if "+" in query
                else "direct"
            )
        attempts: list[str] = []
        answer = cache.get(query)
        cost = 0
        if answer is not None:
            hits += 1
        else:
            for candidate in ORDER[ORDER.index(route) :]:
                if attempts and not options.escalate:
                    break
                if spent + COST[candidate] > options.budget:
                    break
                if attempts:
                    retries += 1
                attempts.append(candidate)
                cost += COST[candidate]
                spent += COST[candidate]
                answer = execute(candidate, query)
                if answer is not None:
                    if options.cache:
                        cache[query] = answer
                    break
        ok = answer == expected
        accepted += int(ok)
        rows.append(
            {
                "query": query,
                "attempts": attempts,
                "answer": answer,
                "ok": ok,
                "cost": cost,
                "status": "accepted"
                if ok
                else "budget"
                if not attempts
                else "unsupported",
                "microseconds": (perf_counter_ns() - started) / 1000,
            }
        )
    return {
        "route": options.route,
        "cases": rows,
        "accepted": accepted,
        "quality": accepted / len(rows),
        "failures": len(rows) - accepted,
        "retries": retries,
        "hits": hits,
        "units": spent,
        "per_accepted": spent / accepted if accepted else None,
        "microseconds": (perf_counter_ns() - start) / 1000,
        "model_tokens": 0,
        "provider_cost": 0,
    }


def compare(options: Options):
    return [
        evaluate(options.model_copy(update={"route": route}))
        for route in [*ORDER, "adaptive"]
    ]


if __name__ == "__main__":
    for result in compare(Options(cache=True, budget=40)):
        print({k: v for k, v in result.items() if k != "cases"})
