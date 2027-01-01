"""Scripted adapter coverage of the real runtime, database and task scheduler."""

import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_membership import apply, create, key_join
from test_planning import spec

import server
from agents import model_adapters, worker_runtime


def register_task(client, auth, *, provider="deterministic", key="notes"):
    agent = (
        client.post(
            "/agents",
            headers=auth,
            json={
                "name": key,
                "shared": True,
                "provider": provider,
                "model": "fixture",
                "permissions": ["task.execute", "knowledge.read", "knowledge.publish"],
            },
        )
        .raise_for_status()
        .json()
    )
    client.put(
        "/plan/tasks",
        headers=auth,
        json=spec(
            key,
            title="Release notes",
            assignee=agent["id"],
        ),
    ).raise_for_status()
    return agent


def wait_state(client, headers, run, state):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        record = (
            client.get(f"/runtime/runs/{run}", headers=headers)
            .raise_for_status()
            .json()
        )
        if record["state"] == state:
            return record
        if record["state"] in ("failed", "cancelled", "indeterminate"):
            pytest.fail(
                f"Expected {state}, got {record['state']}: {record['checkpoint'].get('reason')}"
            )
        time.sleep(0.06)
    pytest.fail(f"Run did not reach {state}: {record['state']}")


def test_agent_tool_clarification_and_review(client, monkeypatch):
    room = create(client)
    calls = []

    def fixture(provider, model, key, system, messages, limit):
        assert provider == "deterministic"
        context = json.loads(messages[-1]["content"])
        calls.append(context)
        action: dict[str, object]
        if len(calls) == 1:
            action = {
                "action": "tool",
                "tool": "count_words",
                "text": "Release on Friday",
            }
        elif len(calls) == 2:
            assert context["recent_checkpoints"][-1]["result"]["words"] == 3
            action = {"action": "question", "question": "Which audience?"}
        elif len(calls) == 3:
            assert context["recent_checkpoints"][-1]["text"] == "Contributors."
            action = {
                "action": "finding",
                "title": "Release audience",
                "content": "Contributors.",
            }
        else:
            assert context["shared_evidence"][0]["content"] == "Contributors."
            action = {
                "action": "submit",
                "summary": "Prepared release notes for contributors.",
                "evidence": [context["shared_evidence"][0]["id"]],
            }
        return model_adapters.Completion(json.dumps(action), 0, 0)

    monkeypatch.setattr(model_adapters, "complete", fixture)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Prepare the release notes",
            },
        ).raise_for_status()
        register_task(client, auth)
        client.put(
            "/plan/tasks", headers=auth, json=spec("review", depends_on=["notes"])
        ).raise_for_status()
        body = {
            "key": "first",
            "task": "notes",
            "tools": ["count_words"],
            "publish_findings": True,
        }
        rid = (
            client.post("/runtime/runs", headers=auth, json=body)
            .raise_for_status()
            .json()["id"]
        )
    with client.websocket_connect("/stream") as reviewer:
        auth, _ = key_join(reviewer, room, "Owner", room["api_key"], True)
        assert (
            client.post("/runtime/runs", headers=auth, json=body)
            .raise_for_status()
            .json()["id"]
            == rid
        )
        run = wait_state(client, auth, rid, "waiting_for_human")
        assert client.post("/plan/claim?key=review", headers=auth).json() is None
        client.post(
            f"/runtime/runs/{rid}/control",
            headers=auth,
            json={
                "action": "answer",
                "version": run["version"],
                "message": "Contributors.",
            },
        ).raise_for_status()
        run = wait_state(client, auth, rid, "verifying")
        assert run["checkpoint"]["verification"]["references_current"]
        assert client.post("/plan/claim?key=review", headers=auth).json() is None
        client.post(
            f"/runtime/runs/{rid}/control",
            headers=auth,
            json={
                "action": "accept",
                "version": run["version"],
            },
        ).raise_for_status()
        assert (
            client.post("/plan/claim?key=review", headers=auth).json()["key"]
            == "review"
        )
        assert len(calls) == 4


def test_run_rejects_cross_room_and_noncoordinator(client, monkeypatch):
    monkeypatch.setattr("agents.agent_runtime.dispatch", lambda store, policy: False)
    room, other = create(client), create(client, "Other")
    application = apply(client, room, "Member")
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as worker,
        client.websocket_connect("/stream") as outsider,
    ):
        auth, _ = key_join(owner, room, "Owner", room["api_key"], True)
        cross, _ = key_join(outsider, other, "Other", other["api_key"], True)
        client.post(
            f"/membership/requests/{application['id']}",
            headers=auth,
            json={
                "action": "approve",
            },
        ).raise_for_status()
        worker_auth, _ = key_join(worker, room, "Member", application["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Prepare notes",
            },
        ).raise_for_status()
        register_task(client, auth)
        body = {"key": "first", "task": "notes"}
        assert (
            client.post("/runtime/runs", headers=worker_auth, json=body).status_code
            == 403
        )
        run = (
            client.post("/runtime/runs", headers=auth, json=body)
            .raise_for_status()
            .json()
        )
        path = f"/runtime/runs/{run['id']}"
        assert client.get(path, headers=cross).status_code == 404
        assert client.post("/plan/claim?key=notes", headers=worker_auth).json() is None
        assert (
            client.post(
                path + "/control",
                headers=worker_auth,
                json={
                    "action": "cancel",
                    "version": run["version"],
                },
            ).status_code
            == 403
        )
        response = (
            client.post(
                path + "/control",
                headers=auth,
                json={
                    "action": "pause",
                    "version": run["version"],
                },
            )
            .raise_for_status()
            .json()
        )
        assert response["state"] == "paused"
        assert (
            client.post(
                path + "/control",
                headers=auth,
                json={
                    "action": "resume",
                    "version": run["version"],
                },
            ).status_code
            == 409
        )
        assert (
            client.post(
                path + "/control",
                headers=auth,
                json={
                    "action": "resume",
                    "version": response["version"],
                },
            )
            .raise_for_status()
            .json()["state"]
            == "ready"
        )


def test_interrupted_hosted_step_is_fenced(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    runner = worker_runtime.run

    async def paused(store, policy, stop, concurrency):
        await stop.wait()

    monkeypatch.setattr(worker_runtime, "run", paused)
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        room = create(client)
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Prepare notes",
            },
        ).raise_for_status()
        agent = register_task(client, auth, provider="openai")
        client.put(
            f"/agents/{agent['id']}/credential",
            headers={
                **auth,
                "X-Provider-Key": "synthetic-key",
            },
        ).raise_for_status()
        rid = (
            client.post(
                "/runtime/runs",
                headers=auth,
                json={
                    "key": "interrupted",
                    "task": "notes",
                    "allow_provider": True,
                },
            )
            .raise_for_status()
            .json()["id"]
        )
        from agents.agent_runtime import ModelStep, claim, finish

        step = claim(server.store, server.policy)
        assert isinstance(step, ModelStep)
        with server.store.connect() as db:
            db.execute(
                "update agent_runs set deadline=now(),fence=%s where id=%s",
                (uuid4(), rid),
            )
    monkeypatch.setattr(worker_runtime, "run", runner)

    def unexpected_call(*args):
        pytest.fail("The worker repeated an interrupted hosted request")

    monkeypatch.setattr(model_adapters, "complete", unexpected_call)
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        run = wait_state(client, auth, rid, "indeterminate")
        assert run["steps"][0]["state"] == "indeterminate"
        finish(
            server.store,
            server.policy,
            step,
            "completed",
            '{"action":"submit","summary":"This late output must be ignored."}',
            {"input_tokens": 10, "output_tokens": 2},
        )
        unchanged = (
            client.get(f"/runtime/runs/{rid}", headers=auth).raise_for_status().json()
        )
        assert unchanged["steps"][0]["state"] == "indeterminate"
        assert unchanged["state"] == "indeterminate"
        assert client.get("/usage", headers=auth).json()["reserved_tokens"] > 0
        client.post(
            f"/runtime/runs/{rid}/control",
            headers=auth,
            json={
                "action": "reconcile",
                "version": run["version"],
                "charged_tokens": 17,
            },
        ).raise_for_status()
        assert client.get("/usage", headers=auth).json()["charged_tokens"] == 17
