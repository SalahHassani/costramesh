"""M87: few rights, more only for an hour, and nothing an agent or a text can raise."""

from test_connect import room

import join
import rights
import server


def setup(client):
    made, headers = room(client)
    answer = client.post(
        "/connect",
        headers=headers,
        json={"name": "codex", "tool": "codex", "can": "both"},
    )
    code = answer.json()["command"].split()[-1]
    keys = client.post("/connect/redeem", json={"code": code}).json()
    [agent] = client.get("/chat/agents", headers=headers).json()["agents"]
    return made, headers, keys, agent["tasks"]


def permissions():
    with server.store.connect() as db:
        return db.execute("select config->'permissions' from agents").fetchone()[0]


def test_an_hour_of_more_rights_ends_by_itself(client):
    _made, headers, _keys, agent = setup(client)
    wanted = {"permission": "task.delegate", "minutes": 60}
    assert (
        client.post(f"/agents/{agent}/grant", headers=headers, json=wanted).status_code
        == 201
    )
    assert set(permissions()) == {"task.execute", "task.delegate"}
    too_long = {**wanted, "minutes": 61}
    assert (
        client.post(
            f"/agents/{agent}/grant", headers=headers, json=too_long
        ).status_code
        == 422
    )
    with server.store.connect() as db:
        db.execute("update temp_rights set until=now()-interval '1 second'")
        assert rights.expire(db) == 1
    assert permissions() == ["task.execute"]


def test_an_agent_cannot_raise_its_rights(client):
    made, _headers, keys, agent = setup(client)
    socket = client.websocket_connect("/stream")
    with socket as ws:
        ws.send_json(
            {
                "sandbox_id": made["sandbox_id"],
                "name": "codex",
                "api_key": keys["api_key"],
                "signer": "A" * 43 + "=",
            }
        )
        bot = {"Authorization": ws.receive_json()["authorization"]}
        wanted = {"permission": "task.delegate"}
        assert (
            client.post(f"/agents/{agent}/grant", headers=bot, json=wanted).status_code
            == 403
        )
        assert client.post("/stop-all", headers=bot).status_code == 403
    worker = {"Authorization": "Bearer " + keys["worker_token"]}
    assert client.post(
        f"/agents/{agent}/grant", headers=worker, json=wanted
    ).status_code in (401, 403)
    assert permissions() == ["task.execute"]


def test_stop_all_quiets_the_chat_and_pauses_agents(client):
    _made, headers, _keys, _agent = setup(client)
    assert client.post("/stop-all", headers=headers).status_code == 200
    state = client.get("/chat", headers=headers).json()
    assert state["mode"] == "quiet" and state["holder"] is None
    with server.store.connect() as db:
        assert db.execute("select bool_and(paused) from agents").fetchone() == (True,)


def test_a_chat_turn_gets_no_tools_whatever_a_message_says(monkeypatch):
    monkeypatch.setenv("MESH_API_KEY", "cm_" + "x" * 43)
    line = join.tool_command("claude-code", "claude", None)
    assert line[line.index("--tools") + 1] == ""
    assert "--restricted" in line and "--strict-mcp-config" in line
    codex = join.tool_command("codex", "codex", None)
    assert 'sandbox_mode="read-only"' in codex and "--ignore-user-config" in codex
    assert "MESH_API_KEY" not in join.environment(("ANTHROPIC_API_KEY",))
