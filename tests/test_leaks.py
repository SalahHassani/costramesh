"""M83: a pasted key is refused before it is stored, and old ones can be removed."""

import time

import pytest
from test_chat_turns import Peer
from test_connect import room

import server
from agents import connect
from core import hashing, redaction
from security import leaks, passkeys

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


def test_a_leaked_key_of_the_sandbox_is_replaced(client):
    made = client.post("/sandboxes", json={"name": "sam", "security": "key"}).json()
    sockets = []

    def headers(key):
        ws = client.websocket_connect("/stream").__enter__()
        sockets.append(ws)
        hello = {"sandbox_id": made["sandbox_id"], "name": "sam", "human": True}
        ws.send_json({**hello, "signer": "A" * 43 + "=", "api_key": key})
        return {"Authorization": ws.receive_json()["authorization"]}

    mine = headers(made["api_key"])
    owner = {**mine, "X-Owner": made["owner"]}
    bot = client.post("/keys", json={"name": "bot"}, headers=owner).json()["api_key"]
    text = {"text": f"look: {bot}"}
    assert client.post("/secrets/replace", json=text, headers=mine).status_code == 403
    new = client.post("/secrets/replace", json=text, headers=owner).json()
    assert new["name"] == "bot" and new["api_key"] != bot
    assert client.post("/secrets/replace", json=text, headers=owner).status_code == 404
    text = {"text": made["api_key"]}
    new = client.post("/secrets/replace", json=text, headers=mine).json()
    assert new["name"] == "sam"
    assert client.get("/chat", headers=mine).status_code == 401
    again = {**headers(new["api_key"]), "X-Owner": made["owner"]}

    wanted = {"name": "codex", "tool": "codex", "can": "tasks"}
    line = client.post("/connect", headers=again, json=wanted).json()["command"]
    code = {"code": line.split()[-1]}
    token = client.post("/connect/redeem", json=code).json()["worker_token"]
    done = client.post("/secrets/replace", json={"text": token}, headers=again)
    assert done.json() == {"agent": "codex"}
    worker = {"Authorization": "Bearer " + token}
    assert client.get("/gateway/worker/contract", headers=worker).status_code == 401
    while sockets:
        sockets.pop().__exit__(None, None, None)


@pytest.mark.parametrize("piece", ["-", "_a", "-eyJ", "password", "-secret"])
def test_no_text_keeps_the_check_busy(piece):
    """The check holds up the whole server, so its time may only grow with the length.
    It took 8 seconds for 16,000 characters, and a diff may have 420,000."""
    text = (piece * 420_000)[:420_000]
    started = time.process_time()
    redaction.suspicious(text)
    assert time.process_time() - started < 2


@pytest.mark.parametrize("path", ["/secrets/replace", "/keys"])
def test_a_replaced_key_leaves_a_thief_no_other_way_in(client, path):
    """Who holds a stolen key can add a passkey of their own, or connect a worker."""
    _made, headers = room(client)
    boss = {"name": "eve", "human": True, "role": "coordinator"}
    stolen = client.post("/keys", json=boss, headers=headers).json()["api_key"]
    with server.store.connect() as db:
        number = db.execute("select id from rooms").fetchone()[0]
        db.execute(
            """insert into passkeys(id,room,name,credential,public_key,label)
            values(gen_random_uuid(),%s,'eve','a','b','thief')""",
            (number,),
        )
        session = passkeys.start_session(db, number, "eve", "")["api_key"]
        assert passkeys.session_valid(db, number, "eve", hashing.digest(session))
        token = connect.worker_key(db, number, "spy", "codex", "", "eve")
    worker = {"Authorization": "Bearer " + token}
    assert client.get("/gateway/worker/contract", headers=worker).status_code == 200
    body = {"text": stolen} if path == "/secrets/replace" else boss
    assert client.post(path, json=body, headers=headers).status_code == 200
    with server.store.connect() as db:
        assert not passkeys.session_valid(db, number, "eve", hashing.digest(session))
        assert not passkeys.has_passkey(db, number, "eve")
    assert client.get("/gateway/worker/contract", headers=worker).status_code == 401
