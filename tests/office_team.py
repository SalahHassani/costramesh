"""Shared fixtures for scripted agent teams. Agents are told apart by their instructions."""

import json

from test_membership import key_join
from test_planning import spec

from agents import model_adapters

WORK = ["task.execute", "agent.message", "knowledge.read", "knowledge.publish"]


def mission(client, headers, **values):
    client.put(
        "/plan/mission",
        headers=headers,
        json={"revision": 0, "objective": "Prepare the notes", **values},
    ).raise_for_status()


def agent(client, headers, name, permissions=WORK, **values):
    return (
        client.post(
            "/agents",
            headers=headers,
            json={
                "name": name,
                "shared": True,
                "instructions": f"I am {name}.",
                "permissions": list(permissions),
                **values,
            },
        )
        .raise_for_status()
        .json()["id"]
    )


def task(client, headers, key, assignee=None, **values):
    client.put(
        "/plan/tasks",
        headers=headers,
        json=spec(key, assignee=assignee, **values),
    ).raise_for_status()


def start(client, headers, name, **values):
    return (
        client.post(
            "/runtime/runs", headers=headers, json={"key": name, "task": name, **values}
        )
        .raise_for_status()
        .json()["id"]
    )


def control(client, headers, rid, action, **values):
    version = client.get(f"/runtime/runs/{rid}", headers=headers).json()["version"]
    return client.post(
        f"/runtime/runs/{rid}/control",
        headers=headers,
        json={"action": action, "version": version, **values},
    )


def script(monkeypatch, scripts):
    """Drive each agent from its own list. The last entry repeats. Return seen contexts."""
    seen: dict[str, list] = {name: [] for name in scripts}

    def complete(provider, model, key, system, messages, limit):
        name = next(name for name in scripts if f"I am {name}." in system)
        context = json.loads(messages[-1]["content"])
        seen[name].append(context)
        steps = scripts[name]
        step = steps[min(len(seen[name]), len(steps)) - 1]
        reply = step(context) if callable(step) else step
        return model_adapters.Completion(
            reply if isinstance(reply, str) else json.dumps(reply), 0, 0
        )

    monkeypatch.setattr(model_adapters, "complete", complete)
    return seen


def owner(ws, room):
    return key_join(ws, room, "Owner", room["api_key"], True)[0]


def recovered(client, room):
    """After a restore no old key works. The owner token gives a new one."""
    body = {"sandbox_id": room["sandbox_id"], "owner": room["owner"]}
    answer = client.post("/admin", json={**body, "action": "recover", "name": "Owner"})
    room["api_key"] = answer.raise_for_status().json()["api_key"]


def submit(text="Done", **values):
    return {"action": "submit", "summary": text, **values}


def events(client, headers, kind):
    return [
        event
        for event in client.get("/plan/events", headers=headers).json()
        if event["kind"] == kind
    ]
