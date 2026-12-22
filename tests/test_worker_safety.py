"""A single bad job must never stop the shared worker lanes."""

import json

import pytest
from test_agent_runtime import register_task, wait_state
from test_artifact_checks import check_state
from test_membership import create, key_join

import agent_actions
import isolated_tools
import model_adapters


def mission(client, headers, **values):
    client.put(
        "/plan/mission",
        headers=headers,
        json={"revision": 0, "objective": "Prepare the notes", **values},
    ).raise_for_status()


def queue_check(client, headers, name, content, profile):
    file = (
        client.post("/files", headers={**headers, "X-Filename": name}, content=content)
        .raise_for_status()
        .json()
    )
    return (
        client.post(
            "/runtime/checks",
            headers=headers,
            json={
                "key": name,
                "task": "notes",
                "file": file["id"],
                "version": 1,
                "profile": profile,
            },
        )
        .raise_for_status()
        .json()["id"]
    )


def start(client, headers, key="first", task="notes", **values):
    return (
        client.post(
            "/runtime/runs", headers=headers, json={"key": key, "task": task, **values}
        )
        .raise_for_status()
        .json()["id"]
    )


def test_lanes_survive_unexpected_job_errors(client, monkeypatch):
    room = create(client)

    def broken(*args):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(isolated_tools, "dispatch", broken)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, headers)
        register_task(client, headers)
        check = queue_check(client, headers, "data.json", b"{}", "json-document")
        check_state(client, headers, check, "passed")
        assert client.get("/worker-ready").status_code == 200


def test_unexpected_adapter_error_ends_the_step(client, monkeypatch):
    room = create(client)

    def broken(*args):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(model_adapters, "complete", broken)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, headers)
        register_task(client, headers)
        run = wait_state(client, headers, start(client, headers), "failed")
        assert run["steps"][0]["state"] == "failed"


def test_excessive_python_nesting_fails_the_check(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, headers)
        register_task(client, headers)
        check = queue_check(
            client, headers, "deep.py", b"-" * 90000 + b"1", "python-syntax"
        )
        entry = check_state(client, headers, check, "failed")
        assert (
            entry["result"]["diagnostic"] == "Invalid or excessively nested document."
        )
        assert client.get("/worker-ready").status_code == 200


def test_unstorable_output_fails_the_run(client, monkeypatch):
    room = create(client)
    monkeypatch.setattr(
        model_adapters,
        "complete",
        lambda *args: model_adapters.Completion(
            '{"action":"progress","note":"a\\u0000b"}', 0, 0
        ),
    )
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, headers)
        register_task(client, headers)
        run = wait_state(client, headers, start(client, headers), "failed")
        assert "invalid" in run["checkpoint"]["reason"]


def test_fenced_json_reply_is_accepted(client, monkeypatch):
    room = create(client)
    reply = "```json\n" + json.dumps({"action": "submit", "summary": "Ready"}) + "\n```"
    monkeypatch.setattr(
        model_adapters,
        "complete",
        lambda *args: model_adapters.Completion(reply, 0, 0),
    )
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        mission(client, headers)
        register_task(client, headers)
        wait_state(client, headers, start(client, headers), "verifying")


@pytest.mark.parametrize("text", ["a\x00b", '"\\u0000"', '{"a":"\\u0000"}'])
def test_document_rejects_null_characters(text):
    with pytest.raises(ValueError):
        agent_actions.document(text)


def test_document_only_unwraps_a_single_fence():
    assert agent_actions.document('```json\n{"a":1}\n```') == '{"a":1}'
    assert agent_actions.document('{"a":1}') == '{"a":1}'
    prose = 'Here it is:\n```json\n{"a":1}\n```'
    assert agent_actions.document(prose) == prose
