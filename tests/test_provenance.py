"""M96: each run says which profile revision it was given, or that it is not known."""

import json
from concurrent.futures import ThreadPoolExecutor

from gateway_worker import connect
from office_team import mission, start, task
from test_agent_runtime import wait_state
from test_instructions import profile
from test_membership import create, key_join
from test_reliable_calls import start_task

import server
from agents import model_adapters


def asking(monkeypatch, seen):
    def answer(provider, model, key, system, messages, limit):
        seen.append(system)
        action = {"action": "question", "question": "Which?"}
        return model_adapters.Completion(json.dumps(action), 0, 0)

    monkeypatch.setattr(model_adapters, "complete", answer)


def test_a_run_shows_the_profile_revision_it_was_given(client, monkeypatch):
    seen: list[str] = []
    asking(monkeypatch, seen)
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, run = start_task(client, room, ws)
        record = wait_state(client, auth, run, "waiting_for_human")
        assert record["profile_revision"] == 1
        client.post(
            f"/runtime/runs/{run}/control",
            headers=auth,
            json={
                "action": "answer",
                "version": record["version"],
                "message": "These.",
            },
        ).raise_for_status()
        for _ in range(100):
            if len(seen) == 2:
                break
            wait_state(client, auth, run, "waiting_for_human")
        assert (
            wait_state(client, auth, run, "waiting_for_human")["profile_revision"] == 1
        )
        # A record from before the revision was noted must not be filled in.
        with server.store.connect() as db:
            db.execute("update agent_run_steps set route=route-'agent_revision'")
        listed = client.get("/runtime/runs", headers=auth).json()
    assert listed[0]["profile_revision"] == "unknown"
    assert len(seen) == 2


def test_a_worker_attempt_is_noted_too(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, auth)
        aid, worker = connect(client, auth, "Builder")
        worker.register().raise_for_status()
        task(client, auth, "build", aid)
        run = start(client, auth, "build", allow_provider=True)
        before = client.get(f"/runtime/runs/{run}", headers=auth).json()
        assert before["profile_revision"] is None  # Nothing was given to anybody yet.
        worker.claim()
        record = client.get(f"/runtime/runs/{run}", headers=auth).json()
    assert record["profile_revision"] == 1


def test_two_edits_at_once_do_not_overwrite_each_other(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        agent = client.post("/agents", headers=auth, json=profile()).json()

        def edit(text):
            body = profile(instructions=text, revision=agent["revision"])
            return client.put(f"/agents/{agent['id']}", headers=auth, json=body)

        with ThreadPoolExecutor(2) as both:
            codes = sorted(a.status_code for a in both.map(edit, ("one", "two")))
    assert codes == [200, 409]
