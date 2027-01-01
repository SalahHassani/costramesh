"""How agents and people share one sandbox, measured with no model.

python -m examples.team_size                     measure and print the report
python -m examples.team_size --output now.json   also keep it

A scripted reply stands in for the model and takes DELAY seconds, so the numbers show how
the work is queued: how many agents run at once and how long a piece of work then takes.
They are synthetic. They say nothing about whether more agents give better results, which
only runs with real models and a judge can show (the study, docs/study.md).
"""

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from fastapi.testclient import TestClient

from agents import model_adapters
from examples import overhead

TASKS = 8
DELAY = 5.0
AGENTS = (1, 2, 4, 8)
LANES = (2, 8)


class Peak:
    """A model that takes a while, and counts how many calls run at the same time."""

    def __init__(self, reply, delay):
        self.reply, self.delay = reply, delay
        self.lock = threading.Lock()
        self.now = self.most = 0

    def __call__(self, *values):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            time.sleep(self.delay)
            return self.reply(*values)
        finally:
            with self.lock:
                self.now -= 1


def together(*calls):
    """Send requests at the same moment and return their status codes."""
    gate = threading.Barrier(len(calls))

    def send(call):
        gate.wait()
        return call().status_code

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(send, calls))


def two_people(client):
    with ExitStack() as open_pages:
        return both_press(client, open_pages)


def both_press(client, open_pages):
    """Two coordinators press the same button at once: start, then accept."""
    ok = overhead.ok
    room = ok(
        client.post(
            "/sandboxes",
            json={"security": "key", "persistent": True, "name": "Owner"},
        )
    )

    # A sign-in lasts while its page is open, so both stay open until the end.
    def sign_in(name, key):
        stream = open_pages.enter_context(client.websocket_connect("/stream"))
        stream.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": name,
                "api_key": key,
                "human": True,
            }
        )
        return {"Authorization": stream.receive_json()["authorization"]}

    first = sign_in("Owner", room["api_key"])
    member = ok(
        client.post(
            "/keys",
            headers={**first, "X-Owner": room["owner"]},
            json={"name": "Brook", "role": "coordinator", "human": True},
        )
    )
    second = sign_in("Brook", member["api_key"])
    ok(
        client.put(
            "/plan/mission",
            headers=first,
            json={"revision": 0, "objective": "Prepare the station report"},
        )
    )
    agent = ok(
        client.post(
            "/agents",
            headers=first,
            json={
                "name": "Agent",
                "shared": True,
                "instructions": "You are an agent.",
                "permissions": ["task.execute", "knowledge.read"],
            },
        )
    )["id"]
    ok(
        client.put(
            "/plan/tasks",
            headers=first,
            json={
                "key": "part",
                "title": "part",
                "instructions": "Read the station log and state what happened.",
                "criteria": "The date is named.",
                "assignee": agent,
            },
        )
    )
    started = together(
        *(
            lambda h=headers, k=key: client.post(
                "/runtime/runs", headers=h, json={"key": k, "task": "part"}
            )
            for headers, key in ((first, "a"), (second, "b"))
        )
    )
    runs = ok(client.get("/runtime/runs", headers=first))
    rid = runs[0]["id"]
    for _ in range(1500):
        run = ok(client.get(f"/runtime/runs/{rid}", headers=first))
        if run["state"] == "verifying":
            break
        time.sleep(0.02)
    accepted = together(
        *(
            lambda h=headers: client.post(
                f"/runtime/runs/{rid}/control",
                headers=h,
                json={"action": "accept", "version": run["version"]},
            )
            for headers in (first, second)
        )
    )
    return {
        "starts_that_made_a_run": min(len(runs), sum(s < 300 for s in started)),
        "accepts_that_counted": sum(status < 300 for status in accepted),
    }


def report():
    os.environ.pop("DATABASE_URL", None)
    # The script asks for the state of every run many times a second. A person does not.
    for name in ("MESH_MEMBER_READS", "MESH_ADDRESS_REQUESTS", "MESH_MEMBER_WRITES"):
        os.environ[name] = "1000000"
    real = model_adapters.complete
    found: dict = {"teams": [], "two_people": {}}
    import server

    for lanes in LANES:
        os.environ["MESH_WORKER_LANES"] = str(lanes)
        with tempfile.TemporaryDirectory() as folder:
            os.environ["PG_LOCAL_DIR"] = str(Path(folder) / "db")
            try:
                with TestClient(server.app) as client:
                    for agents in AGENTS:
                        calls: list[str] = []
                        peak = Peak(overhead.scripted(calls), DELAY)
                        model_adapters.complete = peak
                        measured = overhead.measure(
                            client, calls, agents, chain=False, tasks=TASKS
                        )
                        found["teams"].append(
                            {
                                "lanes": lanes,
                                "agents": agents,
                                "at_once": peak.most,
                                "model_calls": measured["model_calls"],
                                "sent_bytes": measured["sent_bytes"],
                                "seconds": measured["seconds"],
                                "reviews_for_a_person": TASKS,
                            }
                        )
                    model_adapters.complete = overhead.scripted([])
                    found["two_people"] = two_people(client)
            finally:
                model_adapters.complete = real
    return {"conditions": {**overhead.conditions(), "delay_seconds": DELAY}, **found}


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path)
    options = parser.parse_args(arguments)
    found = report()
    print(json.dumps(found, indent=2))
    if options.output:
        options.output.write_text(json.dumps(found, indent=2) + "\n")


if __name__ == "__main__":
    sys.exit(main())
