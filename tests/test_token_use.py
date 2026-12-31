"""M93: one agent answers by default, the prompt cache is asked for, and use is shown."""

import json

from test_agent_runtime import wait_state
from test_chat_turns import discuss, team
from test_membership import create
from test_reliable_calls import answering, start_task

from agents import generation, model_adapters

ANTHROPIC = {
    "provider": "anthropic",
    "model": "m",
    "fallbacks": [],
    "reason": "test",
}


def test_a_normal_message_starts_one_answer(client):
    person, claude, codex = team(client)
    person.say("How should we fix the login bug?")
    assert discuss(claude, codex) == 1


def test_every_agent_that_is_named_answers(client):
    person, claude, codex = team(client)
    for message in ("claude and codex, ideas?", "@claude @codex ideas?"):
        person.say(message)
        assert discuss(claude, codex) == 2, message
    person.press("/chat/settings", mode="quiet")
    person.say("@codex @claude once more")
    assert discuss(claude, codex) == 2


def test_an_agent_can_ask_another_one_by_name(client):
    person, claude, codex = team(client)
    person.say("claude, look at this.")
    assert claude.say("@codex can you check the tests?")["type"] == "ack"
    assert person.state()["holder"] == "codex"
    assert codex.say("They pass, claude.")["type"] == "ack"
    assert person.state()["holder"] is None


def test_a_person_can_still_let_all_agents_discuss(client):
    person, claude, codex = team(client)
    person.press("/chat/settings", mode="team")
    person.say("Discuss this.")
    assert discuss(claude, codex) == 6


def test_the_anthropic_prompt_cache_is_asked_for(monkeypatch):
    seen: list = []
    reply = {
        "content": [{"type": "text", "text": "ok"}],
        "usage": {
            "input_tokens": 5,
            "cache_read_input_tokens": 1000,
            "output_tokens": 2,
        },
    }
    answering(monkeypatch, reply, seen)
    ask = [{"role": "user", "content": "go"}]
    _, _, receipt = generation.run_model(ANTHROPIC, "k", "Stable rules.", ask, 64)
    assert seen[0]["system"] == [
        {
            "type": "text",
            "text": "Stable rules.",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    assert (receipt["input_tokens"], receipt["cached_tokens"]) == (1005, 1000)


def test_a_run_shows_what_it_used(client, monkeypatch):
    action = {"action": "question", "question": "Which audience?"}
    monkeypatch.setattr(
        model_adapters,
        "complete",
        lambda *a: model_adapters.Completion(json.dumps(action), 900, 40, 700),
    )
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        auth, run = start_task(client, room, ws)
        record = wait_state(client, auth, run, "waiting_for_human")
        listed = client.get("/runtime/runs", headers=auth).json()
    used = {"input_tokens": 900, "cached_input_tokens": 700, "output_tokens": 40}
    assert record["usage"] == used == listed[0]["usage"]
