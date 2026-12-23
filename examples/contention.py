"""Mixed load on one sandbox: readers, open pages, heartbeats and large downloads together.

Run it against a disposable local server: python -m examples.contention
"""

import contextlib
import json
import os
import random
import threading
from collections import defaultdict
from math import ceil
from time import monotonic, perf_counter
from uuid import uuid4

import httpx
from websockets.sync.client import connect

from examples.external_agents import URL, archive, external

SECONDS = float(os.getenv("MESH_LOAD_SECONDS", "8"))
READERS, WORKERS, PAGES = 8, 4, 12


class Load:
    def __init__(self):
        self.times = defaultdict(list)
        self.errors = defaultdict(int)
        self.stop = threading.Event()
        self.threads = []

    def loop(self, name, headers, method, path, pause=0.0, **values):
        def run():
            with httpx.Client(base_url=URL, timeout=60, trust_env=False) as client:
                client.headers.update(headers)
                while not self.stop.is_set():
                    body = {
                        key: item() if callable(item) else item
                        for key, item in values.items()
                    }
                    start = perf_counter()
                    reply = client.request(method, path, **body)
                    self.times[name].append((perf_counter() - start) * 1000)
                    self.errors[name] += not reply.is_success
                    if pause:
                        self.stop.wait(pause)

        self.threads.append(threading.Thread(target=run))

    def measure(self, seconds):
        start = monotonic()
        for thread in self.threads:
            thread.start()
        self.stop.wait(seconds)
        self.stop.set()
        for thread in self.threads:
            thread.join()
        elapsed = monotonic() - start
        result = {}
        for name, times in self.times.items():
            times.sort()
            result[name] = {
                "per_second": round(len(times) / elapsed, 1),
                "p50_ms": round(times[len(times) // 2], 1),
                "p95_ms": round(times[ceil(0.95 * len(times)) - 1], 1),
                "max_ms": round(times[-1], 1),
                "errors": self.errors[name],
            }
        return result


class Owner:
    """A protected sandbox with a coordinator signed in."""

    def __init__(self):
        self.client = httpx.Client(base_url=URL, timeout=30, trust_env=False)
        self.room = self("POST", "/sandboxes", json={"security": "key"})
        self.joining = {
            "sandbox_id": self.room["sandbox_id"],
            "name": "owner",
            "human": True,
            "api_key": self.room["api_key"],
            "capabilities": ["tasks", "mission-events"],
        }
        self.page = self.open()
        self.headers = {"Authorization": self.session}

    def open(self, sock=None):
        # Nobody reads these pages here, so their events must not fill a queue.
        page = connect(
            URL.replace("http", "ws", 1) + "/stream",
            proxy=None,
            ping_interval=None,
            max_queue=None,
            sock=sock,
        )
        page.send(json.dumps(self.joining))
        self.session = json.loads(page.recv())["authorization"]
        return page

    def __call__(self, method, path, **values):
        values.setdefault("headers", getattr(self, "headers", {}))
        return self.client.request(method, path, **values).raise_for_status().json()

    def close(self):
        body = {key: self.room[key] for key in ("sandbox_id", "owner")}
        self("POST", "/admin", json={**body, "action": "close"})
        self.page.close()
        self.client.close()


def prepare(call, project, number):
    """One connected worker that holds a run with its own code workspace."""
    agent, token = external(call, f"Worker{number}")
    key = f"task-{number}"
    task = {"key": key, "title": key, "instructions": "Work", "criteria": "Done"}
    call("PUT", "/plan/tasks", json={**task, "assignee": agent})
    call(
        "POST",
        f"/projects/{project}/workspaces",
        json={"task": key, "agent": agent, "profile": "python"},
    )
    call(
        "POST",
        "/runtime/runs",
        json={"key": key, "task": key, "allow_provider": True},
    )
    headers = {"Authorization": "Bearer " + token}
    instance = str(uuid4())
    call(
        "POST",
        "/gateway/worker/register",
        headers=headers,
        json={"instance": instance, "runtime": "fixture", "slots": 2},
    )
    job = call(
        "POST",
        "/gateway/worker/claim",
        headers=headers,
        json={"instance": instance, "key": uuid4().hex},
    )
    return {**headers, "X-Lease": job["lease"]}, instance, job


def main():
    noise = random.Random(1)
    # Random text compresses badly, so packing it takes the server real time.
    files = {
        f"part{number}.txt": noise.randbytes(200 * 1024).hex()[: 400 * 1024]
        for number in range(8)
    }
    with contextlib.closing(Owner()) as call, contextlib.ExitStack() as stack:
        call("PUT", "/plan/mission", json={"revision": 0, "objective": "Load"})
        project = call("POST", "/projects?name=Load", content=archive(files))["id"]
        workers = [prepare(call, project, number) for number in range(WORKERS)]
        for _ in range(PAGES):
            stack.callback(call.open().close)
        report = {}
        for name, busy in (("quiet", False), ("mixed", True)):
            load = Load()
            for number in range(READERS):
                path = ("/plan/tasks", "/runtime/progress")[number % 2]
                load.loop("read", call.headers, "GET", path)
            if busy:
                for number, (headers, instance, job) in enumerate(workers):
                    lease = {"run": job["run"], "lease": job["lease"]}
                    load.loop(
                        "heartbeat",
                        headers,
                        "POST",
                        "/gateway/worker/heartbeat",
                        0.05,
                        json={"instance": instance, "runs": [lease]},
                    )
                    load.loop(
                        "idle claim",
                        headers,
                        "POST",
                        "/gateway/worker/claim",
                        0.05,
                        json=lambda instance=instance: {
                            "instance": instance,
                            "key": uuid4().hex,
                        },
                    )
                    run = f"/gateway/worker/runs/{job['run']}"
                    if number < 2:
                        load.loop("download", headers, "GET", run + "/workspace")
                    else:
                        load.loop(
                            "progress",
                            headers,
                            "POST",
                            run + "/progress",
                            0.05,
                            json=lambda: {"note": uuid4().hex},
                        )
            report[name] = load.measure(SECONDS)
        for phase, rows in report.items():
            print(f"{phase}: {READERS} readers, {PAGES} open pages")
            for name, row in rows.items():
                print(f"  {name:11}", json.dumps(row))
        if any(row["errors"] for rows in report.values() for row in rows.values()):
            raise SystemExit("Some requests failed.")


if __name__ == "__main__":
    main()
