"""Measure one server under load and compare it with fixed limits. Takes about a minute.

python -m examples.performance            measure and compare
python -m examples.performance --json     print the numbers for a record

It starts its own server with an empty database and removes both afterwards. Compare two
versions only on the same computer, with nothing else running.
"""

import argparse
import contextlib
import json
import os
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psutil  # type: ignore[import-untyped]
import psycopg

import recovery

SECONDS = float(os.getenv("MESH_LOAD_SECONDS", "6"))
# A slow shared computer passes these. A lost index, a new global lock or a read of whole
# files into memory does not.
LIMITS = {
    "alone.tasks.p95_ms": ("<", 150),
    "alone.progress.p95_ms": ("<", 200),
    "alone.idle_claim.p95_ms": ("<", 150),
    "mixed.read.p95_ms": ("<", 1000),
    "mixed.heartbeat.p95_ms": ("<", 1500),
    "crowd.beat.p95_ms": ("<", 1500),
    "crowd.note.p95_ms": ("<", 2500),
    "crowd.page.p95_ms": ("<", 1500),
    "work.one_sandbox.per_second": (">", 1),
    "work.four_sandboxes.per_second": (">", 1),
    "work.gain": (">", 0.6),
    "archive.upload_ms": ("<", 5000),
    "archive.download_ms": ("<", 3000),
    "archive.return_ms": ("<", 3000),
    "worker.read_mb": (">", 299),
    "worker.growth_mb": ("<", 50),
    "server.growth_mb": ("<", 200),
    "errors": ("<", 1),
}
# One address stands in for a whole team here, so its limits must not slow the measurement.
UNLIMITED = {
    name: "1000000000"
    for name in ("MESH_MEMBER_READS", "MESH_MEMBER_WRITES", "MESH_ADDRESS_REQUESTS")
}


@contextlib.contextmanager
def running(folder):
    """A server of its own, so no other work changes the numbers."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = {**os.environ, **UNLIMITED, "PG_LOCAL_DIR": folder + "/postgres"}
    settings.pop("DATABASE_URL", None)
    command = [sys.executable, "-m", "uvicorn", "server:app", "--port", str(port)]
    process = subprocess.Popen([*command, "--log-level", "warning"], env=settings)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(300):
            with contextlib.suppress(httpx.TransportError):
                if httpx.get(url + "/ready", timeout=2).is_success:
                    break
            time.sleep(0.1)
        yield url, process.pid
    finally:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


class Waits:
    """Look every 20 ms which statements wait for a lock."""

    def __init__(self, database):
        self.database, self.stop = database, threading.Event()
        self.waiting: Counter[str] = Counter()
        self.looks = self.busy = 0
        self.thread = threading.Thread(target=self.look)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def look(self):
        with psycopg.connect(self.database, autocommit=True) as db:
            while not self.stop.wait(0.02):
                rows = db.execute(
                    """select query from pg_stat_activity
                    where wait_event_type='Lock' and pid<>pg_backend_pid()"""
                ).fetchall()
                self.looks += 1
                self.busy += bool(rows)
                self.waiting.update(re.sub(r"\s+", " ", row[0])[:90] for row in rows)

    def result(self):
        total = sum(self.waiting.values())
        return {
            "share_of_time": round(self.busy / max(self.looks, 1), 2),
            "average_waiting": round(total / max(self.looks, 1), 2),
            "statements": dict(self.waiting.most_common(3)),
        }


def cycle(call, mine, name):
    """One task from the plan to an accepted result with a file."""

    agent, headers, instance = mine

    def send(method, path, **values):
        return call(method, "/gateway/worker/" + path, **values)

    text = {"title": name, "instructions": "Work", "criteria": "Done"}
    call("PUT", "/plan/tasks", json={"key": name, "assignee": agent, **text})
    body = {"key": name, "task": name, "allow_provider": True}
    rid = call("POST", "/runtime/runs", json=body)["id"]
    claim = {"instance": instance, "key": uuid4().hex}
    job = send("POST", "claim", headers=headers, json=claim)
    assert job["run"] == rid
    held = {**headers, "X-Lease": job["lease"]}
    run = f"runs/{rid}/"
    send("POST", run + "progress", headers=held, json={"note": "Working"})
    named = {**held, "X-Filename": name + ".bin"}
    send("PUT", run + "artifacts", headers=named, content=os.urandom(50_000))
    report = {"outcome": "submit", "summary": "Done"}
    done = {"key": uuid4().hex, "report": report}
    send("POST", run + "finish", headers=held, json=done)
    state = call("GET", f"/runtime/runs/{rid}")
    accept = {"action": "accept", "version": state["version"]}
    call("POST", f"/runtime/runs/{rid}/control", json=accept)


def register(call, name, external):
    agent, token = external(call, name)
    headers = {"Authorization": "Bearer " + token}
    instance = str(uuid4())
    body = {"instance": instance, "runtime": "fixture", "slots": 2}
    call("POST", "/gateway/worker/register", headers=headers, json=body)
    return agent, headers, instance


def work(rooms, external, seconds):
    """Four workers finish tasks, all in one sandbox or each in its own."""
    done, failed = [], []
    limit = threading.Event()

    def loop(number):
        call = rooms[number % len(rooms)]
        mine = register(call, f"W{number}-{uuid4().hex[:6]}", external)
        while not limit.is_set():
            try:
                cycle(call, mine, f"t{uuid4().hex[:12]}")
                done.append(number)
            except (httpx.HTTPError, AssertionError) as error:
                failed.append(str(error)[:200])
                return

    threads = [threading.Thread(target=loop, args=(number,)) for number in range(4)]
    start = time.monotonic()
    for thread in threads:
        thread.start()
    limit.wait(seconds)
    limit.set()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - start
    finished = sum(
        item["status"] == "completed"
        for call in rooms
        for item in call("GET", "/plan/tasks")
    )
    return {
        "per_second": round(len(done) / elapsed, 2),
        "finished": len(done),
        "failed": failed,
        "recorded": finished,
    }


def crowd(rooms, held, stack, load):
    """100 open pages and 32 agents that report every second, over all sandboxes."""
    host = urlsplit(os.environ["MESH_URL"])
    for number in range(100):
        # One address may open 48 pages, so these come from four.
        source = (f"127.0.0.{2 + number // 25}", 0)
        link = socket.create_connection((host.hostname, host.port), 10, source)
        stack.callback(rooms[number % len(rooms)].open(link).close)
    for number, (headers, instance, job) in enumerate(held):
        lease = {"run": job["run"], "lease": job["lease"]}
        beat = {"instance": instance, "runs": [lease]}
        load.loop("beat", headers, "POST", "/gateway/worker/heartbeat", 1.0, json=beat)
        place = f"/gateway/worker/runs/{job['run']}/progress"

        def note(number=number):
            return {"note": f"Agent {number} at {time.monotonic()}"}

        load.loop("note", headers, "POST", place, 1.0, json=note)
    for room in rooms:
        load.loop("page", room.headers, "GET", "/runtime/progress", 1.0)


def archives(call, external, archive):
    """The largest usual code tree: 400 files, close to 5 MB that hardly compress."""
    noise = random.Random(1)
    files = {f"src/f{n}.txt": noise.randbytes(6000).hex() for n in range(400)}
    data = archive(files)
    started = time.perf_counter()
    project = call("POST", "/projects?name=Large", content=data)["id"]
    upload = time.perf_counter()
    agent, headers, instance = register(call, "Archive", external)
    text = {"title": "Code", "instructions": "Work", "criteria": "Done"}
    call("PUT", "/plan/tasks", json={"key": "code", "assignee": agent, **text})
    desk = {"task": "code", "agent": agent, "profile": "python"}
    call("POST", f"/projects/{project}/workspaces", json=desk)
    body = {"key": "code", "task": "code", "allow_provider": True}
    call("POST", "/runtime/runs", json=body)
    claim = {"instance": instance, "key": uuid4().hex}
    job = call("POST", "/gateway/worker/claim", headers=headers, json=claim)
    held = {**headers, "X-Lease": job["lease"]}
    place = f"/gateway/worker/runs/{job['run']}/workspace"
    begin = time.perf_counter()
    size = len(call.client.get(place, headers=held).raise_for_status().content)
    download = time.perf_counter()
    files["src/f0.txt"] = "changed"
    changed = {**held, "X-Base": "0"}
    call("PUT", place, headers=changed, content=archive(files))
    end = time.perf_counter()
    return {
        "bytes": size,
        "upload_ms": round((upload - started) * 1000),
        "download_ms": round((download - begin) * 1000),
        "return_ms": round((end - download) * 1000),
    }


def worker_memory(folder):
    """How much the local worker grows while it reads 300 MB from an agent's folder."""
    tree = Path(folder) / "tree"
    tree.mkdir()
    block = os.urandom(1024 * 1024)
    for number in range(75):
        (tree / f"part{number}.bin").write_bytes(block * 4)
    program = """if True:
        import re, sys
        from pathlib import Path
        from bridges import storage
        status = Path("/proc/self/status")
        peak = lambda: int(re.search(r"VmHWM:\\s+(\\d+)", status.read_text())[1]) / 1024
        before = peak()
        found = storage.collect(Path(sys.argv[1]), limits=storage.Limits(total=2**30))
        print(before, peak(), len(found.files))"""
    out = subprocess.run(
        [sys.executable, "-c", program, str(tree)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return {
        "growth_mb": round(float(out[1]) - float(out[0]), 1),
        "read_mb": int(out[2]) * 4,
    }


def measure():
    with TemporaryDirectory(dir=os.getenv("MESH_PERF_DIR")) as folder:
        with running(folder) as (url, pid):
            os.environ["MESH_URL"] = url
            # These read the address when they are imported.
            from examples.contention import PAGES, READERS, Load, Owner, prepare
            from examples.external_agents import archive, external

            before = psutil.Process(pid).memory_info().rss
            result: dict = {}
            with contextlib.ExitStack() as stack:
                uri = stack.enter_context(recovery.local(Path(folder, "postgres")))
                with psycopg.connect(uri) as db:
                    # One person may make 30 changes a minute. Date them back, so that the
                    # server's speed is measured and not this rule.
                    db.execute(
                        """create function backdate() returns trigger language plpgsql as
                        'begin new.at := new.at - interval ''2 minutes''; return new; end';
                        create trigger backdate before insert on audit
                        for each row execute function backdate()"""
                    )
                rooms = []
                for _ in range(5):
                    room = Owner()
                    stack.callback(room.close)
                    room(
                        "PUT",
                        "/plan/mission",
                        json={"revision": 0, "objective": "Load"},
                    )
                    rooms.append(room)
                call = rooms[0]
                project = call("POST", "/projects?name=L", content=archive({"a": "b"}))
                held = [prepare(call, project["id"], number) for number in range(4)]
                headers, instance, _ = held[0]

                def claim():
                    return {"instance": instance, "key": uuid4().hex}

                calls = {
                    "ready": ({}, "GET", "/ready", {}),
                    "tasks": (call.headers, "GET", "/plan/tasks", {}),
                    "progress": (call.headers, "GET", "/runtime/progress", {}),
                    "analytics": (call.headers, "GET", "/analytics", {}),
                    "idle_claim": (
                        headers,
                        "POST",
                        "/gateway/worker/claim",
                        {"json": claim},
                    ),
                }
                result["alone"] = {}
                for name, (access, method, path, values) in calls.items():
                    load = Load()
                    load.loop(name, access, method, path, **values)
                    result["alone"].update(load.measure(SECONDS / 6))

                for _ in range(PAGES):
                    stack.callback(call.open().close)
                load = Load()
                for number in range(READERS):
                    path = ("/plan/tasks", "/runtime/progress")[number % 2]
                    load.loop("read", call.headers, "GET", path)
                for access, worker, job in held:
                    lease = {"run": job["run"], "lease": job["lease"]}
                    beat = {"instance": worker, "runs": [lease]}
                    place = "/gateway/worker/heartbeat"
                    load.loop("heartbeat", access, "POST", place, 0.05, json=beat)
                with Waits(uri) as waits:
                    result["mixed"] = load.measure(SECONDS)
                result["mixed"]["lock_waits"] = waits.result()

                result["work"] = {}
                for name, chosen in (
                    ("one_sandbox", rooms[1:2]),
                    ("four_sandboxes", rooms[1:5]),
                ):
                    earlier = sum(
                        item["status"] == "completed"
                        for room in chosen
                        for item in room("GET", "/plan/tasks")
                    )
                    with Waits(uri) as waits:
                        row = work(chosen, external, SECONDS)
                    row["recorded"] -= earlier
                    row["lock_waits"] = waits.result()
                    result["work"][name] = row
                one, four = result["work"].values()
                result["work"]["gain"] = round(
                    four["per_second"] / max(one["per_second"], 0.01), 2
                )
                result["archive"] = archives(rooms[2], external, archive)
                load = Load()
                agents = [
                    prepare(room, made["id"], number)
                    for room, made in [
                        (
                            room,
                            room(
                                "POST", "/projects?name=C", content=archive({"a": "b"})
                            ),
                        )
                        for room in rooms
                    ]
                    for number in range(10, 17 if room is rooms[0] else 16)
                ]
                crowd(rooms, agents[:32], stack, load)
                with Waits(uri) as waits:
                    result["crowd"] = load.measure(SECONDS)
                result["crowd"]["agents"] = {"count": len(agents[:32])}
                result["crowd"]["lock_waits"] = waits.result()

                after = psutil.Process(pid).memory_info().rss
                result["server"] = {"growth_mb": round((after - before) / 2**20, 1)}
        result["worker"] = worker_memory(folder)
    result["errors"] = (
        sum(
            row["errors"]
            for part in ("alone", "mixed", "crowd")
            for row in result[part].values()
            if "errors" in row
        )
        + sum(len(row["failed"]) for row in (one, four))
        # Every finished task is completed once, and none twice.
        + sum(abs(row["finished"] - row["recorded"]) for row in (one, four))
    )
    return result


def compare(result):
    """Return the limits that were missed."""
    missed = []
    for name, (sign, limit) in LIMITS.items():
        value = result
        for part in name.split("."):
            value = value[part]
        good = value < limit if sign == "<" else value > limit
        print(f"{'ok    ' if good else 'MISSED'} {name:32} {value} {sign} {limit}")
        if not good:
            missed.append(name)
    return missed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    chosen = parser.parse_args()
    result = measure()
    if chosen.json:
        print(json.dumps(result, indent=1))
        return
    for part in ("mixed", "crowd", "work"):
        for name, row in result[part].items():
            print(part, name, json.dumps(row))
    if missed := compare(result):
        raise SystemExit("Slower than allowed: " + ", ".join(missed))


if __name__ == "__main__":
    main()
