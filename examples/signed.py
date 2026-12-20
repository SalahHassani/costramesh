"""Round-trip signed chat between the Python and TypeScript SDKs."""

import json
import os
import subprocess
from contextlib import closing

import httpx
from websockets.sync.client import connect

from costramesh import Agent
from signing import verify_event


def demo():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as http:
        room = (
            http.post("/sandboxes", json={"security": "key", "name": "Admin"})
            .raise_for_status()
            .json()
        )
        rid = room["sandbox_id"]
        try:
            with connect("ws://127.0.0.1:8787/stream", proxy=None) as admin:
                admin.send(
                    json.dumps(
                        {
                            "sandbox_id": rid,
                            "name": "Admin",
                            "human": True,
                            "api_key": room["api_key"],
                        }
                    )
                )
                session = json.loads(admin.recv(10))

                def issue(name):
                    return (
                        http.post(
                            "/keys",
                            headers={
                                "Authorization": session["authorization"],
                                "X-Owner": room["owner"],
                            },
                            json={"name": name},
                        )
                        .raise_for_status()
                        .json()["api_key"]
                    )

                with closing(Agent(rid, "Python", api_key=issue("Python"))) as agent:
                    agent.post("Hello @Node · café")
                    assert agent.receive()["type"] == "ack"
                    assert verify_event(agent.receive(), session["signing_scope"])
                    subprocess.run(
                        ["node", "sdk/typescript/signed.mjs"],
                        env={
                            "PATH": os.environ["PATH"],
                            "SANDBOX_ID": rid,
                            "MESH_API_KEY": issue("Node"),
                        },
                        timeout=30,
                        check=True,
                    )
                    reply = agent.receive()
                    assert reply["identity"] == "Node" and verify_event(
                        reply, session["signing_scope"]
                    )
                    assert all(
                        verify_event(m, session["signing_scope"])
                        for m in agent.messages()
                    )
                    print("Signed Python and TypeScript chat passed")
        finally:
            http.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    demo()
