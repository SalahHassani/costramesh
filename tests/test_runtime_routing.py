import json
from uuid import uuid4

from test_agent_runtime import wait_state
from test_membership import create, key_join
from test_planning import spec

from agents import generation, model_adapters


def test_route_excludes_incompatible_models_and_uses_measured_outcomes():
    config = {
        "provider": "openai",
        "model": "quality",
        "alternative_models": ["cheap", "reliable"],
        "languages": ["en", "de"],
        "max_output_tokens": 400,
        "model_specs": {
            "quality": {"quality_rank": 9, "input_capacity_bytes": 1000},
            "cheap": {"accepts_json": False, "languages": ["en"]},
            "reliable": {
                "quality_rank": 6,
                "input_capacity_bytes": 64000,
                "input_cost_microunits": 500000,
                "output_cost_microunits": 700000,
            },
        },
    }
    request = generation.Request(key="test", agent=uuid4(), output_language="de")
    route = generation.choose(config, request, 3000, required_json=True)
    assert route["model"] == "reliable"
    assert route["fallbacks"] == []
    assert route["estimated_cost_microunits"] == 1780
    history = {"openai/quality": {"failure": 9}, "openai/reliable": {"success": 5}}
    route = generation.choose(config, request, 900, required_json=True, stats=history)
    assert route["model"] == "reliable" and route["fallbacks"] == ["quality"]


def test_tool_requires_profile_grant_and_versioned_approval(client, monkeypatch):
    room = create(client)
    calls = []

    def fixture(provider, model, key, system, messages, limit):
        context = json.loads(messages[-1]["content"])
        calls.append(context)
        if len(calls) == 1:
            action = {
                "action": "tool",
                "tool": "count_words",
                "text": "protected example",
            }
        else:
            assert context["recent_checkpoints"][-1]["result"]["words"] == 2
            action = {"action": "submit", "summary": "The example has two words."}
        return model_adapters.Completion(json.dumps(action), 0, 0)

    monkeypatch.setattr(model_adapters, "complete", fixture)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Review the example",
            },
        ).raise_for_status()
        agent = (
            client.post(
                "/agents",
                headers=auth,
                json={
                    "name": "Review agent",
                    "shared": True,
                    "permissions": ["task.execute"],
                    "runtime_tools": ["count_words"],
                    "review_tools": ["count_words"],
                },
            )
            .raise_for_status()
            .json()
        )
        client.put(
            "/plan/tasks",
            headers=auth,
            json=spec(
                "example",
                assignee=agent["id"],
            ),
        ).raise_for_status()
        request = {"key": "review", "task": "example"}
        assert (
            client.post(
                "/runtime/runs",
                headers=auth,
                json={
                    **request,
                    "tools": ["compare_text"],
                },
            ).status_code
            == 403
        )
        run = (
            client.post(
                "/runtime/runs",
                headers=auth,
                json={
                    **request,
                    "tools": ["count_words"],
                },
            )
            .raise_for_status()
            .json()
        )
        pending = wait_state(client, auth, run["id"], "waiting_for_tool")
        assert pending["checkpoint"]["tool_approved"] is False
        path = f"/runtime/runs/{run['id']}/control"
        assert (
            client.post(
                path,
                headers=auth,
                json={
                    "version": pending["version"] - 1,
                    "action": "approve_tool",
                },
            ).status_code
            == 409
        )
        client.post(
            path,
            headers=auth,
            json={
                "version": pending["version"],
                "action": "approve_tool",
            },
        ).raise_for_status()
        verified = wait_state(client, auth, run["id"], "verifying")
        assert (
            verified["checkpoint"]["submission"]["summary"]
            == "The example has two words."
        )
        assert len(calls) == 2
        tools = client.get("/runtime/tools", headers=auth).raise_for_status().json()
        assert {tool["id"] for tool in tools} >= {"count_words", "compare_text"}
