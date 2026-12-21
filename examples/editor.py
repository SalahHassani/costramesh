"""A CLI claimant and an independent ACP session resume the same protected assignment."""

import json
import os
import subprocess
import sys

import httpx
from websockets.sync.client import connect


def demo():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as client:
        room = (
            client.post("/sandboxes", json={"security": "key", "name": "Human"})
            .raise_for_status()
            .json()
        )
        try:
            with connect("ws://127.0.0.1:8787/stream", proxy=None) as owner:
                owner.send(
                    json.dumps(
                        {
                            "name": "Human",
                            "human": True,
                            "sandbox_id": room["sandbox_id"],
                            "api_key": room["api_key"],
                            "capabilities": ["tasks"],
                        }
                    )
                )
                h = {
                    "Authorization": json.loads(owner.recv(timeout=5))["authorization"],
                    "X-Owner": room["owner"],
                }
                key = (
                    client.post("/keys", headers=h, json={"name": "Editor"})
                    .raise_for_status()
                    .json()["api_key"]
                )
                owner.send(
                    json.dumps(
                        {
                            "action": "create",
                            "key": "first",
                            "value": "Check formatting",
                        }
                    )
                )
                while True:
                    event = json.loads(owner.recv(timeout=5))
                    if event.get("key") == "first":
                        tid = event["id"]
                        break
                env = {
                    "PATH": os.environ["PATH"],
                    "SANDBOX_ID": room["sandbox_id"],
                    "MESH_NAME": "Editor",
                    "MESH_API_KEY": key,
                }
                cmd = [sys.executable, "-m", "bridges.editor"]
                raw = subprocess.check_output(
                    [*cmd, "--cli"],
                    env=env,
                    input=json.dumps(
                        {"op": "claim", "id": tid, "revision": 1, "key": "take"}
                    ),
                    text=True,
                    timeout=15,
                )
                assert json.loads(raw)["type"] == "ack"
                with subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    env=env,
                ) as proc:

                    def rpc(method, params):
                        assert proc.stdin and proc.stdout
                        print(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": 1,
                                    "method": method,
                                    "params": params,
                                }
                            ),
                            file=proc.stdin,
                            flush=True,
                        )
                        reply = json.loads(proc.stdout.readline())
                        if reply.get("method") == "session/update":
                            assert (
                                json.loads(proc.stdout.readline())["result"][
                                    "stopReason"
                                ]
                                == "end_turn"
                            )
                            return json.loads(
                                reply["params"]["update"]["content"]["text"]
                            )
                        return reply["result"]

                    rpc("initialize", {"protocolVersion": 1})
                    sid = rpc("session/new", {"cwd": os.getcwd(), "mcpServers": []})[
                        "sessionId"
                    ]

                    def run(**data):
                        return rpc(
                            "session/prompt",
                            {
                                "sessionId": sid,
                                "prompt": [{"type": "text", "text": json.dumps(data)}],
                            },
                        )

                    assert run(op="events", after=0)["task"]["id"] == tid
                    assert (
                        run(
                            op="submit",
                            id=tid,
                            revision=2,
                            value="Reviewed",
                            key="submit",
                        )["type"]
                        == "ack"
                    )
                    assert proc.stdin
                    proc.stdin.close()
                    proc.wait(timeout=10)
                owner.send(
                    json.dumps(
                        {"id": tid, "revision": 3, "action": "approve", "key": "done"}
                    )
                )
                while True:
                    reply = json.loads(owner.recv(timeout=5))
                    if reply.get("key") == "done":
                        assert reply["type"] == "ack"
                        break
        finally:
            client.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    demo()
