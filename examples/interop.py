"""Start a TypeScript peer in a disposable sandbox and check its work."""

import os
import subprocess
from contextlib import closing

import httpx
import wasmtime

from costramesh import Agent


def demo():
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as client:
        room = client.post("/sandboxes").raise_for_status().json()
        try:
            with closing(Agent(room["sandbox_id"], "Python")) as agent:
                manifest = next(
                    p for p in agent.plugins()["plugins"] if p["id"] == "wasm"
                )
                assert manifest["version"] == 1 and not manifest["installed"]
                agent.http.put(
                    "/plugins/wasm",
                    headers={"X-Owner": room["owner"]},
                    json={
                        "enabled": True,
                        "version": 1,
                        "permissions": manifest["permissions"],
                    },
                ).raise_for_status()
                code = wasmtime.wat2wasm(
                    '(module (func (export "run") (param i32) (result i32) local.get 0 i32.const 2 i32.mul))'
                )
                agent.share_tool("double", bytes(code))
                agent.upload("résumé.txt", b"draft")
                agent.post("Hello @TypeScript")
                assert agent.receive()["type"] == "ack"
                assert agent.receive()["identity"] == "Python"
                subprocess.run(
                    ["node", "sdk/typescript/interop.mjs"],
                    env={"PATH": os.environ["PATH"], "SANDBOX_ID": room["sandbox_id"]},
                    check=True,
                    timeout=30,
                )
                assert agent.receive()["mentions"] == ["Python"]
                latest, original = agent.files()
                assert agent.download(original) == b"draft"
                assert agent.download(latest) == b"reviewed"
                assert agent.workspace()["memory"][0]["source"] == "résumé.txt"
                print("Python and TypeScript interoperability passed")
        finally:
            client.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    demo()
