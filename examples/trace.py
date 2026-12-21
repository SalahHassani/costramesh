"""Follow a task across three workers in two SDKs, then replay without effects."""

import json
import os
import subprocess
from contextlib import ExitStack, closing

import httpx
from websockets.sync.client import connect

from costramesh import Agent


def demo():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as client:
        room = (
            client.post("/sandboxes", json={"security": "key", "name": "Human"})
            .raise_for_status()
            .json()
        )
        try:
            with ExitStack() as stack:
                owner = stack.enter_context(
                    connect("ws://127.0.0.1:8787/stream", proxy=None)
                )
                rid = room["sandbox_id"]
                owner.send(
                    json.dumps(
                        {
                            "name": "Human",
                            "human": True,
                            "sandbox_id": rid,
                            "api_key": room["api_key"],
                            "capabilities": ["tasks"],
                        }
                    )
                )
                h = {
                    "Authorization": json.loads(owner.recv(timeout=5))["authorization"],
                    "X-Owner": room["owner"],
                }
                keys = {
                    n: client.post("/keys", headers=h, json={"name": n})
                    .raise_for_status()
                    .json()["api_key"]
                    for n in ("Ada", "Node", "Cy")
                }
                a, c = [
                    stack.enter_context(
                        closing(Agent(rid, n, tasks=True, api_key=keys[n]))
                    )
                    for n in ("Ada", "Cy")
                ]

                def admin(**cmd):
                    owner.send(json.dumps(cmd))
                    while True:
                        reply = json.loads(owner.recv(timeout=5))
                        if reply.get("key") == cmd["key"]:
                            assert reply["type"] == "ack"
                            return reply["id"]

                tid = admin(action="create", value="Check notice", key="create")

                def send(agent, op, value=""):
                    nonce = agent.task(op, value, item=agent.tasks()[0])
                    while True:
                        event = agent.receive()
                        if event.get("key") == nonce:
                            assert event["type"] == "ack"
                            break

                send(a, "claim")
                send(a, "handoff", "Node")
                subprocess.run(
                    ["node", "examples/trace.mjs"],
                    check=True,
                    timeout=20,
                    env={
                        "PATH": os.environ["PATH"],
                        "SANDBOX_ID": rid,
                        "MESH_API_KEY": keys["Node"],
                    },
                )
                send(c, "accept")
                send(c, "submit", "Reviewed")
                admin(
                    action="approve",
                    id=tid,
                    revision=c.tasks()[0]["revision"],
                    key="approve",
                )

                def replay():
                    cursor = 0
                    events = []
                    while e := a.wait_for_task(cursor, 0, tid):
                        events.append((e["actor"], e["action"]))
                        cursor = e["cursor"]
                    return events

                events = replay()
                assert events == replay() and [n for n, _ in events] == [
                    "Human",
                    "Ada",
                    "Ada",
                    "Node",
                    "Node",
                    "Cy",
                    "Cy",
                    "Human",
                ]
                assert a.tasks()[0]["status"] == "done"
        finally:
            client.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    demo()
