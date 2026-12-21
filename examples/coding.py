"""Three zero-model workers edit a disposable protected Git fixture."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing

import httpx
from websockets.sync.client import connect

from costramesh import Agent
from examples.team import wait_task


def exercise(client, room, stack):
    rid = room["sandbox_id"]
    owner = stack.enter_context(connect("ws://127.0.0.1:8787/stream", proxy=None))
    owner.send(
        json.dumps(
            {
                "sandbox_id": rid,
                "name": "Alex",
                "human": True,
                "role": "coordinator",
                "api_key": room["api_key"],
                "capabilities": ["tasks"],
            }
        )
    )
    h = {"Authorization": json.loads(owner.recv(timeout=5))["authorization"]}
    names = ["Ada", "Ben", "Cy"]
    keys = [
        client.post(
            "/keys",
            headers={**h, "X-Owner": room["owner"]},
            json={"name": n, "role": "worker"},
        )
        .raise_for_status()
        .json()["api_key"]
        for n in names
    ]

    def join(i):
        return stack.enter_context(
            closing(Agent(rid, names[i], tasks=True, api_key=keys[i]))
        )

    agents = list(map(join, range(3)))
    client.post(
        "/plan", headers=h, json={"goal": "Format a notice", "workers": names}
    ).raise_for_status()
    path = "notice/format.py"
    paths = [path, "notice/render.py", path]

    def edit(i):
        agent = agents[i]
        offer = wait_task(agent, "offered")
        agent.task("accept", item=offer)
        claim = agent.claim_code(wait_task(agent, "active", offer["id"]), paths[i])
        state = agent.coding()
        source = state["files"][paths[i]]
        text = [
            source.replace("name.strip()", 'name.strip() or "Guest"'),
            source.replace("return title(name)", 'return f"Hello {title(name)}"'),
            '"""Notice titles."""\n' + source,
        ][i]
        return claim, agent.stage_code(claim, paths[i], text, state["head"])

    with ThreadPoolExecutor(3) as pool:
        edits = list(pool.map(edit, range(3)))
    agents[2].close()
    cy = join(2)
    claim = next(c for c in cy.coding()["claims"] if c["actor"] == "Cy")
    assert claim["overlaps"] == ["Ada"] and claim["lease"] == edits[2][0]["lease"]
    assert len({p["base"] for _, p in edits}) == 1

    def apply(i, head, status):
        c, p = edits[i]
        data = {
            "task": c["task"],
            "lease": c["lease"],
            "candidate": p["id"],
            "digest": p["digest"],
            "head": head,
        }
        assert client.post("/coding/apply", headers=h, json=data).status_code == status

    apply(0, 0, 200)
    apply(1, 0, 409)
    apply(1, 1, 200)
    apply(2, 2, 409)
    change = cy.code_change(claim["candidate"])
    assert change["conflict"]
    edits[2] = (
        claim,
        cy.stage_code(
            claim,
            path,
            '"""Notice titles."""\n' + change["current"],
            change["current_head"],
            reconcile=True,
        ),
    )
    apply(2, 2, 200)
    apply(2, 3, 409)
    final = cy.coding()
    assert final["head"] == 3 and not final["claims"] and len(final["history"]) == 4
    assert (
        "Guest" in final["files"][path]
        and "Notice titles" in final["files"][path]
        and "Hello" in final["files"][paths[1]]
    )
    print("Three workers reconciled a shared fixture at revision 3.")


def demo():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as client:
        room = (
            client.post("/sandboxes", json={"security": "key", "name": "Alex"})
            .raise_for_status()
            .json()
        )
        try:
            with ExitStack() as stack:
                exercise(client, room, stack)
        finally:
            client.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    demo()
