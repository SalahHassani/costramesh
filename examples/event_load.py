"""Measure how events reach open pages through several API processes. About a minute.

python -m examples.event_load            measure and compare with limits
python -m examples.event_load --json     print the numbers for a record

Pages follow sandboxes in which agents report at a steady rate. In the middle a quarter of
the pages lose their connection and come back to another process with their last cursor.
Every page must end with every event, once and in order.
"""

import argparse
import asyncio
import json
import os
import socket
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory

import httpx
import pgserver  # type: ignore[import-untyped]
import psutil  # type: ignore[import-untyped]
import psycopg
from websockets.asyncio.client import connect

from core.work_records import event as work_event
from examples.performance import UNLIMITED

PROCESSES = int(os.getenv("MESH_LOAD_PROCESSES", "2"))
SECONDS = float(os.getenv("MESH_LOAD_SECONDS", "8"))
# Open pages, sandboxes, and events in each sandbox per second. A working agent reports
# every few seconds, so the second line is a room with several busy agents.
LOADS = {"small": (20, 4, 1), "usual": (100, 10, 2), "large": (200, 20, 4)}
LIMITS = {"p95_ms": 1500, "growth_mb": 150, "connections": 80}


class Page:
    """One open office that keeps its cursor, as the browser does."""

    def __init__(self, room, ports, number):
        self.room, self.ports, self.number = room, ports, number
        self.cursor, self.seen, self.late = 0, [], []
        self.repeated = 0

    async def follow(self, ready, lose, end):
        first = True
        while not end.is_set():
            port = self.ports[(self.number + (not first)) % len(self.ports)]
            # Each person has an own address, because one may open only so many pages.
            place = (f"127.0.1.{self.number % 250 + 1}", 0)
            async with connect(
                f"ws://127.0.0.1:{port}/stream", proxy=None, local_addr=place
            ) as page:
                await page.send(
                    json.dumps(
                        {
                            "sandbox_id": self.room["sandbox_id"],
                            "api_key": self.room["api_key"],
                            "name": "Owner",
                            "human": True,
                            "capabilities": ["tasks", "mission-events"],
                            "work_cursor": self.cursor,
                        }
                    )
                )
                if first:
                    ready.release()
                await self.read(page, lose if first else None, end)
                if not end.is_set():
                    page.transport.abort()  # As when a network disappears.
            if not end.is_set():
                await asyncio.sleep(1)
            first = False

    async def read(self, page, lose, end):
        while not end.is_set() and not (
            lose and lose.is_set() and self.number % 4 == 0
        ):
            try:
                packet = json.loads(await asyncio.wait_for(page.recv(), 0.5))
            except TimeoutError:
                continue
            for event in packet.get("events", ()):
                if event["cursor"] <= self.cursor:
                    self.repeated += 1
                    continue
                self.cursor = event["cursor"]
                if event["kind"] == "load.note":
                    self.seen.append(event["payload"]["number"])
                    self.late.append(time.time() - event["payload"]["sent"])


def write(url, room, rate, seconds):
    """What the runtime does when an agent reports: one short transaction for each event."""
    count = int(rate * seconds)
    with psycopg.connect(url) as db:
        found = db.execute(
            "select id from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()
        assert found
        db.commit()
        began = time.monotonic()
        for number in range(count):
            time.sleep(max(0, began + number / rate - time.monotonic()))
            now = {"number": number, "sent": time.time()}
            work_event(db, found[0], None, "Owner", "load.note", **now)
            db.commit()
    return count


async def measure(url, processes, ports, load):
    pages, sandboxes, rate = load
    with httpx.Client(base_url=f"http://127.0.0.1:{ports[0]}", trust_env=False) as web:
        body = {"security": "key", "name": "Owner", "persistent": True}
        rooms = [web.post("/sandboxes", json=body).json() for _ in range(sandboxes)]
    ready, lose, end = asyncio.Semaphore(0), asyncio.Event(), asyncio.Event()
    all_pages = [Page(rooms[n % sandboxes], ports, n) for n in range(pages)]
    following = [asyncio.create_task(p.follow(ready, lose, end)) for p in all_pages]
    for _ in all_pages:
        await ready.acquire()
    await asyncio.sleep(1)
    watched = [psutil.Process(process.pid) for process in processes]
    before = [(p.cpu_times(), p.memory_info().rss) for p in watched]
    began, connections = time.monotonic(), []
    pool, loop = ThreadPoolExecutor(sandboxes), asyncio.get_running_loop()
    writers = [
        loop.run_in_executor(pool, write, url, room, rate, SECONDS) for room in rooms
    ]
    loop.call_later(SECONDS / 2, lose.set)
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as db:
        while not all(writer.done() for writer in writers):
            found = await (
                await db.execute(
                    "select count(*) from pg_stat_activity where backend_type='client backend'"
                )
            ).fetchone()
            assert found
            connections.append(found[0] - 1 - sandboxes)
            await asyncio.sleep(0.25)
    took = time.monotonic() - began
    cpu = [
        sum(p.cpu_times()[:2]) - sum(old[:2])
        for p, (old, _) in zip(watched, before, strict=True)
    ]
    growth = sum(
        p.memory_info().rss - old for p, (_, old) in zip(watched, before, strict=True)
    )
    count = writers[0].result()
    limit = time.monotonic() + 15
    while time.monotonic() < limit and any(len(p.seen) < count for p in all_pages):
        await asyncio.sleep(0.1)
    end.set()
    await asyncio.gather(*following)
    # Pages that were away get old events late, so only the others say how long one takes.
    late = sorted(t * 1000 for p in all_pages if p.number % 4 for t in p.late)
    return {
        "pages": pages,
        "events_per_second": round(count * sandboxes / took, 1),
        "deliveries_per_second": round(sum(len(p.seen) for p in all_pages) / took),
        "p50_ms": round(statistics.median(late)),
        "p95_ms": round(late[int(len(late) * 0.95) - 1]),
        "worst_ms": round(late[-1]),
        "connections": max(connections),
        "cpu_percent": [round(100 * used / took) for used in cpu],
        "growth_mb": round(growth / 2**20, 1),
        "incomplete": sum(p.seen != list(range(count)) for p in all_pages),
        "repeated": sum(p.repeated for p in all_pages),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    ports, processes, result = [], [], {}
    with TemporaryDirectory() as folder:
        database = pgserver.get_server(folder + "/postgres")
        try:
            url = database.get_uri()
            settings = {**os.environ, **UNLIMITED, "DATABASE_URL": url}
            for name in ("CONNECTIONS", "OPEN", "REFUSED"):
                settings[f"MESH_{name}_PER_MINUTE"] = "100000"
            settings["MESH_CONNECTIONS_PER_ADDRESS"] = "1000"
            for _ in range(PROCESSES):
                with socket.socket() as free:
                    free.bind(("127.0.0.1", 0))
                    ports.append(free.getsockname()[1])
                command = [sys.executable, "-m", "uvicorn", "server:app", "--port"]
                command += [str(ports[-1]), "--log-level", "warning"]
                processes.append(subprocess.Popen(command, env=settings))
                for _ in range(200):
                    try:
                        if httpx.get(f"http://127.0.0.1:{ports[-1]}/ready").is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
            for name, load in LOADS.items():
                result[name] = asyncio.run(measure(url, processes, ports, load))
                if not options.json:
                    print(name, json.dumps(result[name]), flush=True)
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(30)
            database.cleanup()
    if options.json:
        print(json.dumps(result, indent=1))
    missed = [
        f"{name}: {key} is {row[key]}, the limit is {most}"
        for name, row in result.items()
        for key, most in LIMITS.items()
        if row[key] > most
    ]
    missed += [
        f"{name}: pages with gaps" for name, r in result.items() if r["incomplete"]
    ]
    if missed:
        raise SystemExit("\n".join(missed))


if __name__ == "__main__":
    main()
