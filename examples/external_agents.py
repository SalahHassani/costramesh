"""Real command line agents repair small programs at the same time, in one sandbox.

This starts the tools you are signed in to and uses a little of your plan:
python -m examples.external_agents claude --model claude=haiku
"""

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from tempfile import TemporaryDirectory

import httpx
from websockets.sync.client import connect

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787").replace("ws", "http", 1)
PROGRAM = '''def median(values):
    """Return the middle value, or the mean of the two middle values."""
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
'''


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as target:
        for path, text in files.items():
            target.writestr(path, text)
    return data.getvalue()


@contextlib.contextmanager
def owner():
    """A protected sandbox with a person signed in, removed afterwards."""
    with httpx.Client(base_url=URL, timeout=30, trust_env=False) as client:
        room = client.post("/sandboxes", json={"security": "key", "name": "Owner"})
        room = room.raise_for_status().json()
        with connect(URL.replace("http", "ws", 1) + "/stream", proxy=None) as stream:
            joining = {"name": "Owner", "human": True, "api_key": room["api_key"]}
            stream.send(json.dumps({"sandbox_id": room["sandbox_id"], **joining}))
            client.headers["Authorization"] = json.loads(stream.recv())["authorization"]

            def call(method, path, **values):
                return client.request(method, path, **values).raise_for_status().json()

            try:
                yield call
            finally:
                client.delete("/sandboxes/" + room["sandbox_id"])


@contextlib.contextmanager
def worker(runtime, token, root, *options):
    """One local worker with its own credential and folder."""
    environment = {**os.environ, "MESH_URL": URL, "MESH_WORKER_TOKEN": token}
    process = subprocess.Popen(
        [sys.executable, "-m", "bridges.worker", runtime, "--root", root, *options],
        env=environment,
    )
    try:
        yield process
    finally:
        process.terminate()
        process.wait(30)


def external(call, name, **values):
    agent = call(
        "POST",
        "/agents",
        json={
            "name": name,
            "provider": "external",
            "shared": True,
            "permissions": ["task.execute", "agent.message", "knowledge.read"],
            **values,
        },
    )["id"]
    return agent, call("POST", f"/gateway/agents/{agent}/credentials", json={})["token"]


def settled(call, runs, seconds=600):
    """Wait until every run needs a person or has ended."""
    limit = time.monotonic() + seconds
    seen: dict[str, tuple] = {}
    while time.monotonic() < limit:
        states = {rid: call("GET", f"/runtime/runs/{rid}") for rid in runs}
        for rid, run in states.items():
            now = (run["state"], run["checkpoint"].get("progress"))
            if seen.get(rid) != now:
                seen[rid] = now
                print(f"{run['task']}: {now[0]} {now[1] or ''}")
        if all(
            run["state"] in ("verifying", "waiting_for_human", "failed", "cancelled")
            for run in states.values()
        ):
            return states
        time.sleep(1)
    raise TimeoutError("The agents did not finish in time.")


def demo(runtimes, models):
    with (
        owner() as call,
        TemporaryDirectory() as folder,
        contextlib.ExitStack() as stack,
    ):
        call(
            "PUT",
            "/plan/mission",
            json={"revision": 0, "objective": "Repair small programs"},
        )
        project = call(
            "POST", "/projects?name=Stats", content=archive({"stats.py": PROGRAM})
        )["id"]
        runs, desks = [], {}
        for runtime in runtimes:
            agent, token = external(call, runtime.capitalize())
            call(
                "PUT",
                "/plan/tasks",
                json={
                    "key": f"fix-{runtime}",
                    "title": "Repair median",
                    "instructions": "median in stats.py is wrong for an even number of values. Fix it.",
                    "criteria": "median([1, 2, 3, 4]) returns 2.5",
                    "assignee": agent,
                },
            )
            desks[f"fix-{runtime}"] = call(
                "POST",
                f"/projects/{project}/workspaces",
                json={"task": f"fix-{runtime}", "agent": agent, "profile": "python"},
            )["id"]
            body = {"key": runtime, "task": f"fix-{runtime}", "allow_provider": True}
            runs.append(call("POST", "/runtime/runs", json=body)["id"])
            options = ["--model", models[runtime]] if runtime in models else []
            stack.enter_context(worker(runtime, token, f"{folder}/{runtime}", *options))
        for run in settled(call, runs).values():
            print(json.dumps(run["checkpoint"].get("submission") or run["checkpoint"]))
            print(json.dumps(run["steps"][-1]))
            assert run["state"] == "verifying", run["state"]
            detail = call("GET", "/projects/workspaces/" + desks[run["task"]])
            print(json.dumps(detail["changes"], indent=1))
            assert [item["path"] for item in detail["changes"]] == ["stats.py"]
        steps = [
            step
            for rid in runs
            for step in call("GET", f"/runtime/runs/{rid}")["steps"]
        ]
        assert all(step["receipt"]["output_tokens"] > 0 for step in steps)
        print("Real external agents passed:", ", ".join(runtimes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtimes", nargs="+")
    parser.add_argument("--model", action="append", default=[], metavar="RUNTIME=MODEL")
    chosen = parser.parse_args()
    demo(chosen.runtimes, dict(item.split("=", 1) for item in chosen.model))
