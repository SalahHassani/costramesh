"""M83: a pasted key is refused before it is stored, and old ones can be removed."""

from test_chat_turns import Peer

import leaks
import server

# Made up here and not real. Split, so that no scanner takes them for real keys.
OURS = ["cm_" + "a1" * 22, "cmw_" + "b2" * 22, "cmi_" + "c3" * 22, "cmc_" + "d4" * 12]
OTHERS = [
    "sk-ant-" + "A1b2" * 10,
    "sk-proj-" + "B2c3" * 10,
    "ghp_" + "C3d4" * 9,
    "AKIA" + "ABCDEFGH12345678",
    "xoxb-" + "123456789012-abcdef",
    "password = " + "hunter2-hunter2",
]


def normal():
    """Text that people really write: code, long numbers, hashes, paths."""
    shapes = (
        "def add_{n}(a, b):\n    return a + b + {n}",
        "Order number {n}{n}{n}4481 arrived on 2026-12-{n}.",
        "The commit 9f8c2b{n}ab41d0e6c7f5a3b2c1d0e9f8a7b6c5d4 broke test_{n}.",
        "See /home/sam/projects/app/src/module_{n}/handler.py line {n}.",
        "The api key is in the vault, ask sam. Ticket {n}.",
        "token_count = {n}000\nmax_tokens = 4096",
        "password: see the manager entry number {n}",
        "uuid 550e8400-e29b-41d4-a716-4466554400{n:02d}",
    )
    return [shape.format(n=n) for n in range(25) for shape in shapes]


def test_few_false_alarms(client):
    with server.store.connect() as db:
        examples = normal()
        assert len(examples) == 200
        assert sum(bool(leaks.find(db, 0, text)) for text in examples) <= 2


def test_keys_are_refused_and_stored_nowhere(client):
    made = client.post("/sandboxes", json={"name": "owner", "security": "open"}).json()
    person = Peer(client, made["sandbox_id"], "sam", human=True)
    agent = Peer(client, made["sandbox_id"], "bot")
    for key in [*OURS, *OTHERS, made["owner"]]:
        for peer in (person, agent):
            answer = peer.say(f"here: {key}")
            assert answer["type"] == "error" and answer["leak"], key[:6]
            assert key not in str(answer)
    with server.store.connect() as db:
        stored = str(db.execute("select body from messages").fetchall())
    assert not any(key in stored for key in [*OURS, *OTHERS, made["owner"]])


def test_override_for_false_alarms_only_and_removal(client):
    made = client.post("/sandboxes", json={"name": "owner", "security": "open"}).json()
    person = Peer(client, made["sandbox_id"], "sam", human=True)

    def post(text, key):
        person.ws.send_json({"text": text, "key": key, "allow": True})
        while (event := person.ws.receive_json()).get("key") != key or event[
            "type"
        ] == "message":
            pass
        return event["type"]

    assert post(OURS[0], "one") == "error"
    assert post(OTHERS[0], "two") == "ack"
    headers = {**person.authorization, "X-Owner": made["owner"]}
    found = client.get("/secrets/scan", headers=headers).json()
    assert [item["kind"] for item in found] == ["other"]
    assert OTHERS[0] not in str(found)
    path = f"/messages/{found[0]['cursor']}/remove"
    assert client.post(path, headers=person.authorization).status_code == 403
    assert client.post(path, headers=headers).status_code == 200
    assert client.get("/secrets/scan", headers=headers).json() == []
