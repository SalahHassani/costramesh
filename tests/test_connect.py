"""M82: one line to copy, a code that works once, and no key on screen."""

import json

import pytest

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
    calls, prompts = [], []
    lost: list[bool] = []

    class Tool:
        returncode, pid = 0, 0

        def __init__(self, line, **kwargs):
            calls.append(line)
            if lost and "--resume" in line:
                self.returncode = 1

        def communicate(self, given, timeout):
            prompts.append(given)
            answer = {
                "result": "PASS" if len(calls) == 2 else "Hello.",
                "session_id": "s1",
            }
            return json.dumps(answer), ""

    monkeypatch.setattr(join.subprocess, "Popen", Tool)
    sent = []

    class Fake:
        name = "claude"
        cursor = 200
        http = type("Http", (), {"post": lambda self, path, json: sent.append(path)})()

        def newest(self):
            last = self.cursor
            return [
                {"identity": "sam", "text": f"m{n}.", "cursor": n}
                for n in range(last - 99, last + 1)
            ]

        def post(self, text, turn, read):
            sent.append((text, turn, read))

    data = {"tool": "claude-code", "name": "claude"}
    chat = join.Chat(tmp_path / "agent.json", data, "claude")
    peer = Fake()
    chat.turn(peer, 3)
    peer.cursor += 1
    chat.turn(peer, 4)
    assert sent == [("Hello.", 3, 200), "/chat/pass"]
    # A long conversation is not read from its start, and later only what is new.
    assert "m200." in prompts[0] and "m170." not in prompts[0]
    assert "m201." in prompts[1] and "m200." not in prompts[1]
    assert "--resume" not in calls[0] and calls[1][-2:] == ["--resume", "s1"]
    assert "--tools" in calls[0] and calls[0][calls[0].index("--tools") + 1] == ""
    assert (tmp_path / "agent.json").stat().st_mode & 0o777 == 0o600
    # Nothing new costs no model call, and a lost session starts anew.
    chat.turn(peer, 5)
    assert len(calls) == 2
    lost.append(True)
    peer.cursor += 1
    chat.turn(peer, 6)
    assert "--resume" in calls[2] and "--resume" not in calls[3]
    assert sent[-1] == ("Hello.", 6, 202)


@pytest.mark.parametrize("ended", ["revoked", "rotated"])
def test_a_waiting_code_ends_with_its_maker_or_the_address(client, ended):
    made, headers = room(client)
    boss = {"name": "eve", "human": True, "role": "coordinator"}
    client.post("/keys", json=boss, headers=headers)
    wanted = {"name": "codex", "tool": "codex"}
    code = code_of(client.post("/connect", headers=headers, json=wanted))
    if ended == "revoked":
        with server.store.connect() as db:
            db.execute("update connect_codes set issuer='eve'")
        client.post("/keys/revoke", json={"name": "eve"}, headers=headers)
    else:
        body = {"sandbox_id": made["sandbox_id"], "owner": made["owner"]}
        assert client.post("/admin", json={**body, "action": "rotate"}).is_success
    assert client.post("/connect/redeem", json={"code": code}).status_code == 404


GIVEN = {
    "sandbox_id": "sbx_" + "a" * 32,
    "name": "claude",
    "tool": "claude-code",
    "can": "chat",
    "about": "",
    "api_key": "cm_" + "b" * 43,
}


@pytest.mark.parametrize(
    "odd",
    [
        {"name": "/../../../.claude/settings"},
        {"sandbox_id": "sbx_/../../x"},
        {"tool": "sh"},
        {"can": "everything"},
        {"api_key": {"a": 1}},
    ],
)
def test_a_server_cannot_choose_where_the_connector_writes(odd):
    with pytest.raises(SystemExit):
        join.received("https://mesh.example", {**GIVEN, **odd})


def test_the_connector_takes_only_what_it_asked_for():
    """An extra field could start a worker on a repository, or add options to the tool."""
    extra = {"url": "https://other", "repo": "/", "pulls": True, "session": "--x"}
    found = join.received("https://mesh.example", {**GIVEN, **extra})
    assert found == {"url": "https://mesh.example", **GIVEN}
