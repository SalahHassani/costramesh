"""What CostraMesh itself adds to a mission, measured with no model at all.

python -m examples.overhead                      measure and print the report
python -m examples.overhead --output now.json    also keep it
python -m examples.overhead --compare old.json   refuse or compare with an earlier report

A scripted reply stands in for the model and answers at once, so the numbers are the cost of
orchestration: how many model calls a piece of work takes, how much each one sends, how
much of that the call before had already sent, and how long the server needs around them.
They are synthetic. They say nothing about what a real model would cost or how good its
work would be. It starts its own database and removes it afterwards.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient

from agents import model_adapters

# Four tasks each time, arranged differently.
SCENARIOS = {
    "one agent, independent tasks": {"agents": 1, "chain": False},
    "four agents, independent tasks": {"agents": 4, "chain": False},
    "four agents, each after the one before": {"agents": 4, "chain": True},
}
TASKS = 4
NOTE = "The pump was replaced and the flow is 42 litres per minute. " * 5
MOST_SECONDS = 60


def ok(response):
    return response.raise_for_status().json()


def shared_start(one: str, other: str) -> int:
    """Bytes at the start that two requests have in common: what a provider's prompt
    cache could reuse."""
    first, second = one.encode(), other.encode()
    length = next(
        (place for place, (a, b) in enumerate(zip(first, second)) if a != b),
        min(len(first), len(second)),
    )
    return length


def scripted(calls):
    def complete(provider, model, key, system, messages, limit):
        calls.append(system + "".join(item["content"] for item in messages))
        reply = json.dumps({"action": "submit", "summary": NOTE})
        # No model ran, so there is no token count to report.
        return model_adapters.Completion(reply, None, None)

    return complete


def run_scenario(client, agents, chain, tasks=TASKS):
    """One sandbox, driven through the public routes. The caller patched the model."""
    room = ok(
        client.post(
            "/sandboxes",
            json={"security": "key", "persistent": True, "name": "Owner"},
        )
    )
    with client.websocket_connect("/stream") as stream:
        stream.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": "Owner",
                "api_key": room["api_key"],
                "human": True,
            }
        )
        headers = {"Authorization": stream.receive_json()["authorization"]}
        ok(
            client.put(
                "/plan/mission",
                headers=headers,
                json={"revision": 0, "objective": "Prepare the station report"},
            )
        )
        team = [
            ok(
                client.post(
                    "/agents",
                    headers=headers,
                    json={
                        "name": f"Agent {number}",
                        "shared": True,
                        "instructions": f"You are agent {number}.",
                        "permissions": ["task.execute", "knowledge.read"],
                    },
                )
            )["id"]
            for number in range(agents)
        ]
        keys = [f"part-{number}" for number in range(tasks)]
        for number, key in enumerate(keys):
            ok(
                client.put(
                    "/plan/tasks",
                    headers=headers,
                    json={
                        "key": key,
                        "title": key,
                        "instructions": "Read the station log and state what happened.",
                        "criteria": "The date and the flow are named.",
                        "assignee": team[number % agents],
                        "depends_on": keys[number - 1 : number] if chain else [],
                    },
                )
            )
        began = time.monotonic()
        waiting = set(keys)
        started: dict[str, str] = {}
        while waiting or started:
            for key in sorted(waiting):
                answer = client.post(
                    "/runtime/runs", headers=headers, json={"key": key, "task": key}
                )
                if answer.is_success:
                    waiting.discard(key)
                    started[key] = answer.json()["id"]
            for key, rid in list(started.items()):
                run = ok(client.get(f"/runtime/runs/{rid}", headers=headers))
                if run["state"] == "verifying":
                    ok(
                        client.post(
                            f"/runtime/runs/{rid}/control",
                            headers=headers,
                            json={"action": "accept", "version": run["version"]},
                        )
                    )
                    del started[key]
                elif run["state"] in ("failed", "indeterminate", "cancelled"):
                    raise RuntimeError(f"{key} ended as {run['state']}.")
            if time.monotonic() - began > MOST_SECONDS:
                raise RuntimeError("The scenario did not finish.")
            time.sleep(0.02)
        elapsed = time.monotonic() - began
        events = len(ok(client.get("/plan/events", headers=headers)))
    return elapsed, events


def measure(client, calls, agents, chain, tasks=TASKS):
    calls.clear()
    statements = [0]
    real = psycopg.Cursor.execute

    def counting(*args, **values):
        statements[0] += 1
        return real(*args, **values)

    psycopg.Cursor.execute = counting  # type: ignore[method-assign]
    try:
        elapsed, events = run_scenario(client, agents, chain, tasks)
    finally:
        psycopg.Cursor.execute = real  # type: ignore[method-assign]
    sizes = [len(text.encode()) for text in calls]
    # For each call, the longest start that an earlier call had already sent.
    reused = sum(
        max((shared_start(text, earlier) for earlier in calls[:number]), default=0)
        for number, text in enumerate(calls)
    )
    return {
        "tasks": tasks,
        "model_calls": len(calls),
        "sent_bytes": sum(sizes),
        "largest_call_bytes": max(sizes),
        "reusable_start_bytes": reused,
        "events": events,
        # Includes what the server's own loops ask meanwhile, so it varies a little.
        "database_statements": statements[0],
        "seconds": round(elapsed, 2),
        "input_tokens": None,
        "output_tokens": None,
    }


def conditions():
    root = Path(__file__).parents[1]
    found = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        check=False,
        cwd=root,
        capture_output=True,
        text=True,
    )
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": found.stdout.strip() or "unknown",
        "version": (root / "VERSION").read_text().strip(),
        "python": platform.python_version(),
        "system": f"{platform.system()} {platform.release()} {platform.machine()}",
        "processors": os.cpu_count(),
        "model": "none: a scripted reply",
        "tokens": "not measured: no provider counted any",
    }


# What must be the same for two reports to say anything about each other.
SAME = ("system", "processors", "python", "model")


def compare(old, new):
    differs = [
        name for name in SAME if old["conditions"][name] != new["conditions"][name]
    ]
    if differs:
        raise SystemExit(
            "These two runs cannot be compared. Different: " + ", ".join(differs) + "."
        )
    for name, now in new["scenarios"].items():
        before = old["scenarios"].get(name)
        if not before or before["tasks"] != now["tasks"]:
            print(f"{name}: not in the earlier run, or a different amount of work")
            continue
        for key in (
            "model_calls",
            "sent_bytes",
            "largest_call_bytes",
            "database_statements",
            "seconds",
        ):
            print(f"{name}: {key} {before[key]} -> {now[key]}")


def report():
    os.environ.pop("DATABASE_URL", None)
    calls: list[str] = []
    real = model_adapters.complete
    with tempfile.TemporaryDirectory() as folder:
        os.environ["PG_LOCAL_DIR"] = str(Path(folder) / "db")
        import server

        model_adapters.complete = scripted(calls)
        try:
            with TestClient(server.app) as client:
                found = {
                    name: measure(client, calls, **values)
                    for name, values in SCENARIOS.items()
                }
        finally:
            model_adapters.complete = real
    return {"conditions": conditions(), "scenarios": found}


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare", type=Path)
    options = parser.parse_args(arguments)
    found = report()
    print(json.dumps(found, indent=2))
    if options.output:
        options.output.write_text(json.dumps(found, indent=2) + "\n")
    if options.compare:
        compare(json.loads(options.compare.read_text()), found)


if __name__ == "__main__":
    sys.exit(main())
