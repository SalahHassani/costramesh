"""M84: who can chat, who takes tasks, why nobody answers, and tasks from a message."""

from test_connect import room

from agents import roster

QUIET = {
    "mode": "quiet",
    "only_agent": None,
    "used": 0,
    "turn_limit": 6,
    "stopped": False,
}


def agent(name, chat=True, state="ready", problem=""):
    return {
        "name": name,
        "chat": chat,
        "tasks": None,
        "state": state,
        "problem": problem,
    }


def test_every_reason_names_a_fix():
    some = [agent("claude")]
    cases = [
        (None, [], "add"),
        (None, [agent("x", chat=False)], "add"),
        (QUIET, some, "everyone"),
        ({**QUIET, "mode": "only", "only_agent": "codex"}, some, "everyone"),
        (None, [agent("claude", state="offline")], "connect"),
        ({**QUIET, "mode": "everyone", "used": 6}, some, "write"),
        ({**QUIET, "mode": "everyone", "stopped": True}, some, "write"),
    ]
    for state, agents, fix in cases:
        assert roster.why(state, agents)["fix"] == fix, (state, agents)
    unsigned = agent("claude", state="offline", problem="claude is not signed in.")
    assert "signed in" in roster.why(None, [unsigned])["reason"]
    assert roster.why(None, some) is None


def test_a_message_becomes_a_task_only_when_a_person_starts_it(client):
    _made, headers = room(client)
    answer = client.post(
        "/connect",
        headers=headers,
        json={"name": "codex", "tool": "codex", "can": "tasks"},
    )
    code = answer.json()["command"].split()[-1]
    worker = client.post("/connect/redeem", json={"code": code}).json()
    found = client.get("/chat/agents", headers=headers).json()
    [codex] = found["agents"]
    assert codex["tasks"] and not codex["chat"] and codex["state"] == "offline"
    assert client.get("/chat/tasks", headers=headers).json() == []
    mission = {"revision": 0, "objective": "Fix the login"}
    assert client.put("/plan/mission", headers=headers, json=mission).status_code == 200
    task = {
        "key": "chat-1",
        "title": "Fix the login",
        "instructions": "Fix it.",
        "criteria": "A person accepts the result.",
        "assignee": codex["tasks"],
    }
    made = client.put("/plan/tasks", headers=headers, json=task)
    assert made.status_code == 200, made.text
    run = {
        "key": "chat-1",
        "task": "chat-1",
        "allow_provider": True,
        "allow_unknown_cost": True,
    }
    started = client.post("/runtime/runs", headers=headers, json=run)
    assert started.status_code == 202, started.text
    link = {"task": "chat-1", "message": 1, "agent": "codex"}
    assert client.post("/chat/tasks", headers=headers, json=link).status_code == 201
    [chip] = client.get("/chat/tasks", headers=headers).json()
    assert chip["title"] == "Fix the login" and chip["message"] == 1
    bearer = {"Authorization": "Bearer " + worker["worker_token"]}
    assert client.post("/chat/tasks", headers=bearer, json=link).status_code == 401
