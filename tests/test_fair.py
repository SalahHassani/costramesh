"""M85: several agents start under one limit, and the chat has a daily limit."""

from test_chat_turns import discuss, team

from agents import ledger


class Waiting:
    """Stands in for the database: how many agents wait to start."""

    def __init__(self, agents):
        self.agents = agents

    def execute(self, *_):
        return self

    def fetchone(self):
        return (self.agents,)


def test_each_start_takes_a_fair_part_and_the_total_is_never_passed():
    left, taken = 3600, []
    for waiting in (4, 3, 2, 1):
        part = ledger.fair(Waiting(waiting), 1, "seconds", left)
        taken.append(part)
        left -= part
    assert taken == [900, 900, 900, 900] and left == 0
    assert ledger.fair(Waiting(9), 1, "seconds", 300) == 120
    assert ledger.fair(Waiting(9), 1, "seconds", 50) == 50


def test_the_daily_limit_stops_agents_and_not_people(client):
    person, claude, codex = team(client)
    person.press("/chat/settings", daily=2, mode="team")
    person.say("Go on.")
    assert discuss(claude, codex) == 2
    assert claude.say("More.")["type"] == "error"
    assert person.say("I can still write.")["type"] == "ack"
    state = person.state()
    assert (
        state["holder"] is None and state["note"] == "daily" and state["day_used"] == 2
    )
