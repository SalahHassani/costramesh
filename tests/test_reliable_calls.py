"""M92: answers arrive whole or say that they are not, and a slow model keeps its lease."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from test_agent_runtime import register_task, wait_state
from test_membership import create, key_join

from agents import generation, model_adapters

ROUTE = {"provider": "ollama", "model": "m", "fallbacks": [], "reason": "test"}
ASK = [{"role": "user", "content": "go"}]


def ollama(text="ok", **extra):
    return {
        "message": {"content": text},
        "prompt_eval_count": 1,
        "eval_count": 1,
        **extra,
    }


def answering(monkeypatch, reply, seen=None):
    """Send every request of the adapter to a fixed answer."""
    original = httpx.Client

    def handle(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(
        model_adapters.httpx,
        "Client",
        lambda *a, **k: original(*a, transport=httpx.MockTransport(handle), **k),
    )


def test_a_long_action_arrives_whole(monkeypatch):
    action = json.dumps({"action": "submit", "summary": "x" * 20000, "end": True})
    answering(monkeypatch, ollama(action))
    state, text, _ = generation.run_model(ROUTE, "", "s", ASK, 4096)
    assert state == "completed" and json.loads(text)["end"]


def test_ollama_is_told_its_context_window(monkeypatch):
    seen: list = []
    answering(monkeypatch, ollama(), seen)
    generation.run_model(ROUTE, "", "s", ASK, 64)
    monkeypatch.setenv("MESH_OLLAMA_CONTEXT", "32768")
    generation.run_model(ROUTE, "", "s", ASK, 64)
    assert [sent["options"]["num_ctx"] for sent in seen] == [8192, 32768]


@pytest.mark.parametrize(
    "provider, reply",
    [
        (
            "openai",
            {
                "choices": [
                    {"message": {"content": "Half"}, "finish_reason": "length"}
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        ),
        (
            "anthropic",
            {
                "content": [{"type": "text", "text": "Half"}],
                "stop_reason": "max_tokens",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        ),
        ("ollama", ollama("Half", done_reason="length")),
    ],
)
def test_an_answer_cut_by_the_model_is_incomplete(monkeypatch, provider, reply):
    answering(monkeypatch, reply)
    route = {**ROUTE, "provider": provider}
    state, text, receipt = generation.run_model(route, "k", "s", ASK, 64)
    assert (state, text) == ("incomplete", "Half")
    assert receipt["stop"] in ("length", "max_tokens")


def test_a_refusal_is_incomplete_and_not_called_an_output_limit(monkeypatch):
    reply = {
        "content": [{"type": "text", "text": "Half"}],
        "stop_reason": "refusal",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    answering(monkeypatch, reply)
    state, _, receipt = generation.run_model(
        {**ROUTE, "provider": "anthropic"}, "k", "s", ASK, 64
    )
    assert state == "incomplete"
    assert model_adapters.cut_reason(receipt["stop"]) == (
        "The model service ended the answer early (refusal)."
    )


def test_every_compose_service_that_calls_models_gets_the_settings():
    root = Path(__file__).parent.parent
    services = re.split(r"\n  (?=\w+:\n)", (root / "compose.yaml").read_text())
    calling = [text for text in services if text.startswith(("app:", "worker:"))]
    assert len(calling) == 2
    for text in calling:
        assert "MESH_MODEL_TIMEOUT:" in text and "MESH_OLLAMA_CONTEXT:" in text


def test_a_call_longer_than_thirty_seconds_succeeds():
    class Slow(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(32)
            body = json.dumps(ollama("late but whole")).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 11434), Slow) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            state, text, _ = generation.run_model(ROUTE, "", "s", ASK, 64)
        finally:
            server.shutdown()
    assert (state, text) == ("completed", "late but whole")


def test_the_timeout_can_be_set(monkeypatch):
    class Stuck(BaseHTTPRequestHandler):
        def do_POST(self):
            time.sleep(3)
            body = json.dumps(ollama("too late")).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setenv("MESH_MODEL_TIMEOUT", "1")
    with ThreadingHTTPServer(("127.0.0.1", 11434), Stuck) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            state, _, _ = generation.run_model(ROUTE, "", "s", ASK, 64)
        finally:
            server.shutdown()
    # The request may have reached the model, so it is not tried again.
    assert state == "indeterminate"


def start_task(client, room, ws):
    auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
    client.put(
        "/plan/mission", headers=auth, json={"revision": 0, "objective": "Ship."}
    ).raise_for_status()
    register_task(client, auth)
    body = {"key": "go", "task": "notes"}
    run = client.post("/runtime/runs", headers=auth, json=body).raise_for_status()
    return auth, run.json()["id"]


def test_a_cut_action_is_not_applied(client, monkeypatch):
    action = json.dumps({"action": "question", "question": "Which?"})
    monkeypatch.setattr(
        model_adapters,
        "complete",
        lambda *a: model_adapters.Completion(action, 1, 1, stop="length"),
    )
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, run = start_task(client, room, ws)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            record = client.get(f"/runtime/runs/{run}", headers=auth).json()
            if record["state"] == "failed":
                break
            time.sleep(0.1)
    assert record["state"] == "failed"
    assert "output limit" in record["checkpoint"]["reason"]
    assert record["steps"][-1]["state"] == "incomplete"


def test_leases_outlast_the_longest_call(client, monkeypatch):
    monkeypatch.setenv("MESH_MODEL_TIMEOUT", "600")
    left: list = []
    import server

    def slow(*args):
        with server.store.connect() as db:
            left.extend(
                db.execute(
                    """select extract(epoch from a.deadline-clock_timestamp()),
                      extract(epoch from l.expires-clock_timestamp())
                    from agent_runs a join work_leases l
                      on l.room=a.room and l.token=a.work_token"""
                ).fetchone()
            )
        action = {"action": "question", "question": "Which?"}
        return model_adapters.Completion(json.dumps(action), 1, 1)

    monkeypatch.setattr(model_adapters, "complete", slow)
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, run = start_task(client, room, ws)
        wait_state(client, auth, run, "waiting_for_human")
    deadline, lease = left
    assert deadline > 2 * 600 and lease > deadline
