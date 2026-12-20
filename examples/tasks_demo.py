"""Race two workers on one task, then review the winning submission."""

from concurrent.futures import ThreadPoolExecutor

import httpx

from costramesh import Agent


def event(agent, types):
    while True:
        msg = agent.receive()
        if msg["type"] in types:
            return msg


def claim(agent, item):
    agent.task("claim", item=item)
    return event(agent, {"ack", "error"})["type"]


def demo(room):
    agents = [Agent(room, n, tasks=True) for n in ("owner", "alpha", "beta")]
    owner, *workers = agents
    try:
        for a in agents:
            assert a.receive()["items"] == []
        owner.task("create", "Write a greeting")
        assert owner.receive()["type"] == "ack"
        item = owner.receive()["items"][0]
        for worker in workers:
            assert worker.receive()["items"][0]["id"] == item["id"]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, workers, [item, item]))
        assert sorted(results) == ["ack", "error"]
        winner = workers[results.index("ack")]
        task = winner.receive()["items"][0]
        assert task["status"] == "active"
        winner.task("submit", "Hello from the team", task)
        assert winner.receive()["type"] == "ack"
        while True:
            task = owner.receive()["items"][0]
            if task["status"] == "review":
                break
        owner.task("approve", item=task)
        assert owner.receive()["type"] == "ack"
        assert owner.receive()["items"][0]["status"] == "done"
        print("Concurrent claims and review passed")
    finally:
        for a in agents:
            a.close()


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as c:
        r = c.post("/sandboxes").raise_for_status().json()
        try:
            demo(r["sandbox_id"])
        finally:
            c.post("/admin", json={**r, "action": "close"}).raise_for_status()
