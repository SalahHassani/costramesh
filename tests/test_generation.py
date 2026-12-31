import json
import time

import httpx
from test_membership import create, key_join

from agents import model_adapters


def wait_for_run(client, path, headers, rid):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        run = next(
            run
            for run in client.get(path + "/runs", headers=headers)
            .raise_for_status()
            .json()
            if run["id"] == rid
        )
        if run["state"] not in ("queued", "running"):
            return run
        time.sleep(0.1)
    raise AssertionError("Generation did not reach a terminal state")


def test_usage_and_fallback_for_owned_conversation(client, monkeypatch):
    room = create(client)
    calls = []

    def provider(request):
        calls.append(request)
        assert request.url == "https://api.openai.com/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        context = json.loads(request.content)["messages"]
        assert sum("Shared answer" in row["content"] for row in context) == 1
        assert all("Private answer" not in row["content"] for row in context)
        if len(calls) == 1:
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Model answer with synthetic-key"}}
                ],
                "usage": {
                    "prompt_tokens": 25,
                    "completion_tokens": 3,
                    "prompt_tokens_details": {"cached_tokens": 2},
                },
            },
        )

    original = httpx.Client

    def fake_client(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(provider), **kwargs)

    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        agent = (
            client.post(
                "/agents",
                headers=headers,
                json={
                    "name": "Ada",
                    "provider": "openai",
                    "model": "quality",
                    "alternative_models": ["economy"],
                    "permissions": ["conversation.reply", "knowledge.read"],
                },
            )
            .raise_for_status()
            .json()
        )
        client.put(
            f"/agents/{agent['id']}/credential",
            headers={**headers, "X-Provider-Key": "synthetic-key"},
        ).raise_for_status()
        thread = (
            client.post(
                "/conversations",
                headers=headers,
                json={
                    "title": "Conversation",
                    "agents": [agent["id"]],
                },
            )
            .raise_for_status()
            .json()
        )
        path = f"/conversations/{thread['id']}"
        client.post(
            path + "/messages", headers=headers, json={"key": "1", "text": "Question"}
        ).raise_for_status()
        for visibility, content in (
            ("sandbox", "Shared answer"),
            ("private", "Private answer"),
        ):
            client.post(
                "/knowledge",
                headers=headers,
                json={
                    "title": "Question",
                    "content": content,
                    "visibility": visibility,
                },
            ).raise_for_status()
        request = {"key": "generation", "agent": agent["id"]}
        assert (
            client.post(path + "/reply", headers=headers, json=request).status_code
            == 403
        )
        monkeypatch.setattr(model_adapters.httpx, "Client", fake_client)
        request["allow_external"] = True
        client.put(
            "/usage/budget", headers=headers, json={"tokens": 0}
        ).raise_for_status()
        assert (
            client.post(path + "/reply", headers=headers, json=request).status_code
            == 409
        )
        assert not calls
        client.put(
            "/usage/budget", headers=headers, json={"tokens": 5000}
        ).raise_for_status()
        receipt = (
            client.post(path + "/reply", headers=headers, json=request)
            .raise_for_status()
            .json()
        )
        assert receipt["state"] == "queued"
        receipt = wait_for_run(client, path, headers, receipt["id"])
        assert receipt["state"] == "completed"
        assert receipt["route"]["model"] == "economy"
        assert receipt["receipt"]["model"] == "quality"
        assert receipt["receipt"]["input_tokens"] == 25
        assert receipt["receipt"]["cached_tokens"] == 2
        assert (
            client.post(path + "/reply", headers=headers, json=request).json()
            == receipt
        )
        assert len(calls) == 2 and len(receipt["route"]["evidence"]) == 1
        budget = client.get("/usage", headers=headers).raise_for_status().json()
        assert budget["charged_tokens"] == 28 and budget["reserved_tokens"] == 0
        assert (
            client.get(path + "/messages", headers=headers).json()[-1]["text"]
            == "Model answer with [redacted]"
        )
