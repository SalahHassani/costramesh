import base64
import time
from uuid import uuid4

import wasmtime as wasm
from fastapi.testclient import TestClient
from test_generation import wait_for_run
from test_membership import create, key_join
from test_planning import spec

import server
from agents import model_adapters, worker_runtime
from security import plugins


def test_background_recovery_fences_hosted_calls(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    runner = worker_runtime.run

    async def paused(store, policy, stop, concurrency):
        await stop.wait()

    monkeypatch.setattr(worker_runtime, "run", paused)
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        room = create(client)
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        jobs = []
        for provider in ("deterministic", "openai"):
            agent = (
                client.post(
                    "/agents",
                    headers=headers,
                    json={
                        "name": provider,
                        "provider": provider,
                        "model": "sample",
                        "permissions": ["conversation.reply"],
                    },
                )
                .raise_for_status()
                .json()
            )
            if provider == "openai":
                client.put(
                    f"/agents/{agent['id']}/credential",
                    headers={
                        **headers,
                        "X-Provider-Key": "synthetic",
                    },
                ).raise_for_status()
            thread = (
                client.post(
                    "/conversations",
                    headers=headers,
                    json={
                        "title": provider,
                        "agents": [agent["id"]],
                    },
                )
                .raise_for_status()
                .json()
            )
            path = f"/conversations/{thread['id']}"
            client.post(
                path + "/messages",
                headers=headers,
                json={
                    "key": "message",
                    "text": "Finish after restart",
                },
            ).raise_for_status()
            run = (
                client.post(
                    path + "/reply",
                    headers=headers,
                    json={
                        "key": "queued",
                        "agent": agent["id"],
                        "allow_external": provider == "openai",
                    },
                )
                .raise_for_status()
                .json()
            )
            assert run["state"] == "queued"
            jobs.append((path, run["id"]))
        with server.store.connect() as db:
            db.execute(
                """update generation_jobs set attempts=1,lease=%s,expires=now() where run=%s""",
                (uuid4(), jobs[1][1]),
            )
            db.execute(
                "update generation_runs set state='running' where id=%s", (jobs[1][1],)
            )

    original = model_adapters.complete

    def safe_complete(provider, *args):
        assert provider == "deterministic"
        return original(provider, *args)

    monkeypatch.setattr(worker_runtime, "run", runner)
    monkeypatch.setattr(model_adapters, "complete", safe_complete)
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        local, hosted = (wait_for_run(client, path, headers, run) for path, run in jobs)
        assert local["state"] == "completed"
        assert hosted["state"] == "indeterminate"
        assert client.get("/usage", headers=headers).json()["reserved_tokens"] > 0
        client.post(
            f"/usage/runs/{hosted['id']}/reconcile", headers=headers, json={"tokens": 7}
        ).raise_for_status()
        assert client.get("/usage", headers=headers).json()["charged_tokens"] == 7


def test_scheduled_wasm_execution(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=headers,
            json={
                "revision": 0,
                "objective": "Compute the increment",
            },
        ).raise_for_status()
        client.put(
            "/plan/tasks", headers=headers, json=spec("compute")
        ).raise_for_status()
        client.put(
            "/plugins/wasm",
            headers={**headers, "X-Owner": room["owner"]},
            json={
                "enabled": True,
                "version": 1,
                "permissions": plugins.CATALOG["wasm"]["permissions"],
            },
        ).raise_for_status()
        code = wasm.wat2wasm(
            '(module (func (export "run") (param i32) (result i32) local.get 0 i32.const 1 i32.add))'
        )
        client.post(
            "/tools",
            headers=headers,
            json={"name": "increment", "code": base64.b64encode(code).decode()},
        ).raise_for_status()
        client.post(
            "/plan/tasks/compute/wasm",
            headers=headers,
            json={
                "tool": "increment",
                "argument": 41,
            },
        ).raise_for_status()
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            task = client.get("/plan/tasks", headers=headers).json()[0]
            if task["status"] == "completed":
                assert task["result"] == "42"
                break
            time.sleep(0.1)
        else:
            raise AssertionError("The scheduled tool did not finish")
