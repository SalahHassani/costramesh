"""What a model is sent stays inside its limits, nothing essential is dropped without a
word, and a number that no provider reported is not shown as measured."""

import json
from uuid import UUID

import pytest
from fastapi import HTTPException
from test_reliable_calls import ASK, ROUTE, answering, ollama

from agents import generation, model_router
from core import limits
from knowledge import context_builder

LOCAL = {
    "provider": "ollama",
    "model": "small",
    "max_output_tokens": 1000,
    "languages": ["en"],
}
ENGLISH = generation.Request(key="k", agent=UUID(int=1), output_language="en")


@pytest.mark.parametrize(
    "name, value",
    [
        ("MESH_MODEL_TIMEOUT", "0"),
        ("MESH_MODEL_TIMEOUT", "inf"),
        ("MESH_OLLAMA_CONTEXT", "-1"),
        ("MESH_OLLAMA_CONTEXT", "lots"),
        ("MESH_CHAT_CONTEXT", "100000000"),
    ],
)
def test_a_wrong_limit_is_refused_by_name(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        limits.check()


def test_a_local_model_is_not_sent_more_than_its_window_holds(monkeypatch):
    # Ollama drops the start of a longer prompt, which is where the instructions are.
    with pytest.raises(HTTPException):
        model_router.choose(LOCAL, ENGLISH, 30_000)
    monkeypatch.setenv("MESH_OLLAMA_CONTEXT", "32768")
    assert model_router.choose(LOCAL, ENGLISH, 30_000)["model"] == "small"


@pytest.mark.parametrize(
    "provider, reply",
    [
        ("openai", {"choices": [{"message": {"content": "Yes"}}]}),
        ("anthropic", {"content": [{"type": "text", "text": "Yes"}]}),
        ("ollama", {"message": {"content": "Yes"}, "eval_count": 1}),
    ],
)
def test_missing_usage_keeps_the_answer_and_reports_no_number(
    monkeypatch, provider, reply
):
    answering(monkeypatch, reply)
    route = {**ROUTE, "provider": provider}
    state, text, receipt = generation.run_model(route, "k", "s", ASK, 64)
    assert (state, text) == ("completed", "Yes")
    assert receipt["usage"] == "not reported"
    assert not {"input_tokens", "output_tokens"} & receipt.keys()


def test_reported_usage_is_kept(monkeypatch):
    answering(monkeypatch, ollama())
    _, _, receipt = generation.run_model(ROUTE, "", "s", ASK, 64)
    assert "input_tokens" in receipt and "usage" not in receipt


def packet():
    return {
        "task": "Write it",
        "instructions": "Keep this " * 100,
        "recent_checkpoints": [{"note": "old " * 300}, {"note": "newest"}],
        "shared_evidence": [{"id": "e1", "content": "a" * 900}],
        "memory": [{"content": "m" * 900}],
    }


def size(payload):
    return len(json.dumps(payload).encode())


def test_optional_parts_go_first_and_the_model_is_told():
    payload = packet()
    most = size(payload) - 1000
    left = limits.fit(payload, lambda: size(payload), most)
    assert size(payload) <= most
    assert payload["recent_checkpoints"] == [{"note": "newest"}]
    assert payload["instructions"] == packet()["instructions"]
    assert payload["left_out"] == left and "checkpoint" in left[0]
    # When nothing optional is left, what is essential stays whole for the caller to see.
    limits.fit(payload, lambda: size(payload), 10)
    assert payload["instructions"] == packet()["instructions"]
    assert payload["shared_evidence"] == [] and payload["memory"] == []


def test_a_conversation_keeps_the_newest_message_and_marks_what_it_cut():
    rows = [("n" * 5000, "person")] + [
        (str(n) + "o" * 5000, "person") for n in range(30)
    ]
    recent, left = context_builder.recent_messages(rows, 12_000)
    assert recent[0]["content"] == "n" * 5000
    assert "left out" in recent[1]["content"]
    assert sum(len(item["content"]) for item in recent) <= 12_000 + 200
    assert left
