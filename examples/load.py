"""Small loopback-only read benchmark over a disposable populated room."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from math import ceil
from threading import Barrier
from time import perf_counter

import httpx

from costramesh import Agent


def measure(peers, rounds=20):
    barrier = Barrier(len(peers), timeout=15)

    def read(agent):
        barrier.wait()
        elapsed = []
        for _ in range(rounds):
            start = perf_counter()
            rows = agent.messages()
            if len(rows) != 10 or rows[-1]["text"] != "sample 9":
                raise ValueError("Incomplete history")
            elapsed.append((perf_counter() - start) * 1000)
        return elapsed

    with ThreadPoolExecutor(max_workers=len(peers)) as pool:
        start = perf_counter()
        times = sorted(t for group in pool.map(read, peers) for t in group)
        throughput = len(times) / (perf_counter() - start)
    p95 = times[ceil(0.95 * len(times)) - 1]
    print(
        f"{len(peers)} readers, {len(times)} requests, {throughput:.1f} req/s, p95 {p95:.1f} ms, zero errors"
    )
    return throughput >= 20 and p95 < 250


def main():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as http:
        room = http.post("/sandboxes").raise_for_status().json()
        try:
            with ExitStack() as stack:
                peers = []
                for i in range(16):
                    agent = stack.enter_context(
                        closing(Agent(room["sandbox_id"], f"reader{i}"))
                    )
                    peers.append(agent)
                    if i == 0:
                        for n in range(10):
                            agent.post(f"sample {n}")
                            assert agent.receive()["type"] == "ack"
                            assert agent.receive()["type"] == "message"
                    agent.messages()
                passed = [measure(peers[:n]) for n in (1, 4, 8, 16)]
                if not passed[2]:
                    raise SystemExit("Eight-reader target missed")
        finally:
            http.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    main()
