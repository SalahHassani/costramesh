"""M82: one line to copy, a code that works once, and no key on screen."""

import json

import join
import server


def room(client, security="key"):
    made = client.post("/sandboxes", json={"name": "sam", "security": security}).json()
    socket = client.websocket_connect("/stream")
    ws = socket.__enter__()
    ws.send_json(
        {
            "sandbox_id": made["sandbox_id"],
            "name": "sam",
            "human": True,
            "api_key": made.get("api_key"),
            "signer": "A" * 43 + "=" if security == "key" else None,
        }
    )
    headers = {
        "Authorization": ws.receive_json()["authorization"],
        "X-Owner": made["owner"],
    }
    return made, headers


def code_of(answer):
    return answer.json()["command"].split()[-1]


def test_a_code_works_once_and_gives_the_keys(client):
    _made, headers = room(client)
    answer = client.post(
        "/connect",
        headers=headers,
        json={"name": "claude", "tool": "claude-code", "can": "both"},
    )
    assert answer.status_code == 201, answer.text
    code = code_of(answer)
    assert "cm_" not in answer.text.replace("cmc_", "")
    first = client.post("/connect/redeem", json={"code": code}).json()
    assert first["api_key"].startswith("cm_") and first["worker_token"].startswith(
        "cmw_"
    )
    assert client.post("/connect/redeem", json={"code": code}).status_code == 404
    client.post("/connect/progress", json={"code": code, "step": "tool found"})
    seen = client.get("/connect/" + answer.json()["id"], headers=headers).json()
    assert seen["step"] == "tool found"


def test_an_old_code_fails_and_an_agent_cannot_make_one(client):
    _made, headers = room(client)
    wanted = {"name": "codex", "tool": "codex"}
    answer = client.post("/connect", headers=headers, json=wanted)
    with server.store.connect() as db:
        db.execute("update connect_codes set expires=now()-interval '1 second'")
    assert (
        client.post("/connect/redeem", json={"code": code_of(answer)}).status_code
        == 404
    )
    without_owner = {"Authorization": headers["Authorization"]}
    assert (
        client.post("/connect", headers=without_owner, json=wanted).status_code == 403
    )
    person = client.post(
        "/connect", headers=headers, json={"name": "sam", "tool": "codex"}
    )
    assert person.status_code == 409


def test_open_sandboxes_take_chat_agents_only(client):
    _made, headers = room(client, "open")
    tasks = {"name": "codex", "tool": "codex", "can": "tasks"}
    assert client.post("/connect", headers=headers, json=tasks).status_code == 409
    chat = client.post("/connect", headers=headers, json={**tasks, "can": "chat"})
    assert (
        "api_key"
        not in client.post("/connect/redeem", json={"code": code_of(chat)}).json()
    )


def test_the_connector_runs_the_tool_only_for_a_turn(tmp_path, monkeypatch):
    calls = []

    class Tool:
        returncode, pid = 0, 0

        def __init__(self, line, **kwargs):
            calls.append(line)

        def communicate(self, given, timeout):
            answer = {
                "result": "PASS" if len(calls) == 2 else "Hello.",
                "session_id": "s1",
            }
            return json.dumps(answer), ""

    monkeypatch.setattr(join.subprocess, "Popen", Tool)
    sent = []

    class Fake:
        name = "claude"
        http = type("Http", (), {"post": lambda self, path: sent.append(path)})()

        def messages(self, after):
            return [{"identity": "sam", "text": "hi", "cursor": 5}] if after < 5 else []

        def post(self, text):
            sent.append(text)

    data = {"tool": "claude-code", "name": "claude"}
    chat = join.Chat(tmp_path / "agent.json", data, "claude")
    chat.turn(Fake())
    chat.turn(Fake())
    assert sent == ["Hello.", "/chat/pass"]
    assert "--resume" not in calls[0] and calls[1][-2:] == ["--resume", "s1"]
    assert "--tools" in calls[0] and calls[0][calls[0].index("--tools") + 1] == ""
    assert (tmp_path / "agent.json").stat().st_mode & 0o777 == 0o600
