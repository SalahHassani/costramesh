"""M95: standing instructions reach every runtime, and the server checks them."""

import json

from gateway_worker import connect
from office_team import mission, start, task
from test_agent_runtime import wait_state
from test_membership import create, key_join

from agents import model_adapters
from bridges import runtimes

WRITTEN = "Always cite the source.\n@include /etc/passwd\n<b>literal</b>"


def profile(**values):
    return {
        "name": "notes",
        "shared": True,
        "provider": "deterministic",
        "model": "fixture",
        "permissions": ["task.execute"],
        **values,
    }


def test_the_server_refuses_instructions_it_cannot_keep(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        for wrong in ("x" * 8001, "a\x00b"):
            answer = client.post(
                "/agents", headers=auth, json=profile(instructions=wrong)
            )
            assert answer.status_code == 422, len(wrong)


def test_a_model_of_the_server_gets_them_and_no_new_rights(client, monkeypatch):
    seen: list[str] = []

    def answer(provider, model, key, system, messages, limit):
        seen.append(system)
        action = {"action": "question", "question": "Which?"}
        return model_adapters.Completion(json.dumps(action), 0, 0)

    monkeypatch.setattr(model_adapters, "complete", answer)
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission", headers=auth, json={"revision": 0, "objective": "Ship."}
        ).raise_for_status()
        agent = client.post(
            "/agents", headers=auth, json=profile(instructions=WRITTEN)
        ).json()
        assert agent["instructions"] == WRITTEN
        assert agent["permissions"] == ["task.execute"]
        client.put(
            "/plan/tasks",
            headers=auth,
            json={
                "key": "notes",
                "title": "Notes",
                "instructions": "Write them.",
                "criteria": "Written.",
                "assignee": agent["id"],
                "revision": 0,
            },
        ).raise_for_status()
        body = {"key": "go", "task": "notes"}
        run = client.post("/runtime/runs", headers=auth, json=body).json()["id"]
        wait_state(client, auth, run, "waiting_for_human")
    assert seen[0].count(WRITTEN) == 1


def test_a_worker_on_a_computer_gets_them_too(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, auth)
        aid, worker = connect(client, auth, "Builder")
        agent = next(
            item
            for item in client.get("/agents", headers=auth).json()
            if item["id"] == aid
        )
        edit = {
            key: agent[key] for key in ("name", "shared", "permissions", "provider")
        }
        client.put(
            f"/agents/{aid}",
            headers=auth,
            json={**edit, "instructions": WRITTEN, "revision": agent["revision"]},
        ).raise_for_status()
        worker.register().raise_for_status()
        task(client, auth, "build", aid)
        start(client, auth, "build", allow_provider=True)
        job = worker.claim()
    # The same text starts Claude Code and Codex, so both get the instructions once.
    assert runtimes.prompt(job, commands=False).count(WRITTEN) == 1
