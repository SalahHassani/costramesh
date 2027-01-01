"""M81: agents discuss without @names, one at a time, within the limits of the people."""

import time

import server
from agents import chat_turns


class Peer:
    """A page or a turn taking agent on the live connection."""

    def __init__(self, client, room, name, human=False, about=""):
        self.socket = client.websocket_connect("/stream")
        self.ws = self.socket.__enter__()
        self.ws.send_json(
            {
                "sandbox_id": room,
                "name": name,
                "human": human,
                "capabilities": ["turns"],
                "about": about,
            }
        )
        self.joined = self.ws.receive_json()
        self.authorization = {"Authorization": self.joined["authorization"]}
        self.name, self.client, self.count = name, client, 0

    def say(self, text):
        """Post and return the answer to the post: an ack or an error."""
        self.count += 1
        key = f"{self.name}-{self.count}"
        self.ws.send_json({"text": text, "key": key})
        while True:
            event = self.ws.receive_json()
            if event.get("key") == key and event["type"] in ("ack", "error"):
                return event

    def state(self):
        return self.client.get("/chat", headers=self.authorization).json()

    def press(self, path, **body):
        answer = self.client.post(path, headers=self.authorization, json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def close(self):
        self.socket.__exit__(None, None, None)


def sandbox(client):
    return client.post("/sandboxes", json={"name": "owner", "security": "open"}).json()[
        "sandbox_id"
    ]


def team(client, *abouts):
    room = sandbox(client)
    person = Peer(client, room, "sam", human=True)
    agents = [
        Peer(client, room, name, about=about)
        for name, about in zip(("claude", "codex"), abouts or ("", ""), strict=True)
    ]
    for agent in agents:
        # Each new agent may say hello once, which counts for no limit.
        if agent.state()["holder"] == agent.name:
            assert agent.say("Hello.")["type"] == "ack"
    return person, *agents


def discuss(*agents):
    """Let the holder answer until nobody holds the turn."""
    said = 0
    by_name = {a.name: a for a in agents}
    while holder := agents[0].state()["holder"]:
        answer = by_name[holder].say(f"Point {said}.")
        assert answer["type"] == "ack", answer
        said += 1
        assert said <= 20
    return said


def test_agents_discuss_without_mentions_and_stop_at_the_limit(client):
    person, claude, codex = team(client)
    person.press("/chat/settings", mode="team")
    person.say("How should we fix the login bug?")
    assert discuss(claude, codex) == 6
    assert claude.say("One more.")["type"] == "error"
    assert codex.say("One more.")["type"] == "error"


def test_only_the_holder_writes_and_plain_names_and_roles_choose(client):
    person, claude, _codex = team(
        client, "design and writing", "python tests and debugging"
    )
    person.say("Please look at the failing python tests.")
    assert person.state()["holder"] == "codex"
    assert claude.say("Me first.")["type"] == "error"
    person.press("/chat/stop")
    person.say("claude what do you think?")
    assert person.state()["holder"] == "claude"


def test_only_quiet_mention_and_stop(client):
    person, claude, codex = team(client)
    person.press("/chat/settings", mode="only", only="claude")
    person.say("Any idea?")
    assert codex.say("Mine.")["type"] == "error"
    assert discuss(claude, codex) == 1
    person.press("/chat/settings", mode="quiet")
    person.say("Thinking aloud.")
    assert person.state()["holder"] is None
    assert claude.say("Sure.")["type"] == "error"
    person.say("@codex just this once")
    assert codex.say("Here.")["type"] == "ack"
    assert codex.say("Again.")["type"] == "error"
    person.press("/chat/settings", mode="everyone", limit=2)
    person.say("Go on.")
    person.press("/chat/stop")
    holder_after_stop = person.state()["holder"]
    assert holder_after_stop is None
    assert claude.say("Late answer.")["type"] == "error"


def test_a_silent_agent_loses_the_turn(client, monkeypatch):
    person, claude, codex = team(client)
    person.say("claude?")
    with server.store.connect() as db:
        db.execute("update chat_turns set since=now()-interval '2 minutes'")
        room = db.execute("select room from chat_turns").fetchone()[0]
        chat_turns.move_on(db, room)
    assert person.state()["holder"] == "codex"
    codex.close()
    claude.close()
    # A busy computer may take a moment to notice that they left.
    limit = time.monotonic() + 5
    while person.state()["holder"] and time.monotonic() < limit:
        with server.store.connect() as db:
            chat_turns.move_on(db, room)
        time.sleep(0.05)
    state = person.state()
    assert state["holder"] is None and state["note"] == "nobody"


def test_two_quick_messages_keep_one_turn_and_agents_cannot_press_stop(client):
    person, _claude, codex = team(client)
    person.say("First.")
    before = person.state()
    person.say("Second.")
    after = person.state()
    assert (after["holder"], after["grant_no"]) == (
        before["holder"],
        before["grant_no"],
    )
    for path in ("/chat/stop", "/chat/settings"):
        refused = client.post(path, headers=codex.authorization, json={})
        assert refused.status_code == 403


def answer(agent, text, **more):
    """Answer like join.py does, with the turn and the last message it has read."""
    agent.count += 1
    key = f"{agent.name}-{agent.count}"
    agent.ws.send_json({"text": text, "key": key, **more})
    while True:
        event = agent.ws.receive_json()
        if event.get("key") == key and event["type"] in ("ack", "error"):
            return event


def last(peer):
    return peer.client.get("/messages", headers=peer.authorization).json()[-1]["cursor"]


def test_a_message_sent_while_an_agent_works_is_answered_too(client):
    person, claude, _codex = team(client)
    person.say("claude, plan the work.")
    first = last(person)
    turn = person.state()["grant_no"]
    person.say("And name the risks.")
    second = last(person)
    assert answer(claude, "A plan.", turn=turn, read=first)["type"] == "ack"
    state = person.state()
    assert state["holder"] == "claude" and state["grant_no"] == turn + 1
    assert answer(claude, "Risks.", turn=turn + 1, read=second)["type"] == "ack"
    assert person.state()["holder"] is None


def test_an_answer_from_before_stop_is_not_taken_for_the_next_one(client):
    person, claude, _codex = team(client)
    person.say("claude, plan the work.")
    old = person.state()["grant_no"]
    person.press("/chat/stop")
    person.say("claude, something else.")
    assert answer(claude, "The old plan.", turn=old)["type"] == "error"
    assert claude.press("/chat/working", turn=old) == {"mine": False}
    claude.press("/chat/pass", turn=old)
    assert person.state()["holder"] == "claude"


def test_a_person_gets_the_next_agent_when_the_first_one_passes_or_fails(client):
    person, claude, codex = team(client)
    person.say("claude, who can help?")
    claude.press("/chat/pass")
    assert person.state()["holder"] == "codex"
    codex.press("/chat/pass", failed=True)
    state = person.state()
    assert state["holder"] is None and state["note"] == "failed"
    # Later in a discussion a pass ends it.
    person.say("claude, again.")
    claude.say("Here.")
    codex.press("/chat/pass")
    assert person.state()["holder"] is None


def test_an_older_agent_does_not_take_the_turn_of_another(client):
    person, _claude, _codex = team(client)
    with server.store.connect() as db:
        room = db.execute("select invite from rooms").fetchone()[0]
    person.say("claude, plan. @old, look too.")
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"sandbox_id": room, "name": "old", "human": False})
        ws.receive_json()
        ws.send_json({"text": "Looked.", "key": "old-1"})
        while ws.receive_json()["type"] not in ("ack", "error"):
            pass
    state = person.state()
    assert state["holder"] == "claude" and state["used"] == 1
