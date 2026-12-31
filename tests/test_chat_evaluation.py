"""M90: the same twenty questions every time. Who is asked first, and how many turns
the chat takes. Scripted agents cost nothing and say nothing about answer quality."""

import json
from pathlib import Path

from test_chat_turns import discuss, team

from missions import collaboration

CASES = json.loads(Path(__file__).with_name("chat_questions.json").read_text())


def test_twenty_questions(client, monkeypatch):
    # Twenty discussions in a few seconds are more changes than a minute allows.
    monkeypatch.setattr(collaboration, "guard", lambda *_: "")
    person, claude, codex = team(client, *CASES["agents"].values())
    wrong, turns = [], []
    for question, expected in CASES["questions"]:
        person.say(question)
        if person.state()["holder"] != expected:
            wrong.append(question)
        turns.append(discuss(claude, codex))
    print(f"right {20 - len(wrong)}/20, turns {sum(turns)}, wrong: {wrong}")
    assert len(CASES["questions"]) == 20
    # Measured on 24 December 2026. The misses share no word with a description.
    assert len(wrong) <= 3, wrong
    assert max(turns) <= 6
