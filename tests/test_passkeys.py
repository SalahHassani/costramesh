"""M86: passkey sign-in with a simulated authenticator, sessions and recovery codes."""

import hashlib
import json
import uuid
from base64 import urlsafe_b64encode

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from test_connect import room

import server
from security import passkeys

ORIGIN = "http://testserver"
PAGE = {"origin": ORIGIN}


def b64(data):
    return urlsafe_b64encode(data).rstrip(b"=").decode()


class Authenticator:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id, self.count = b"device-1" * 2, 0
        self.flags = 0x05  # The person was there and proved who they are.

    def client(self, kind, options):
        return json.dumps(
            {"type": kind, "challenge": options["challenge"], "origin": ORIGIN}
        ).encode()

    def data(self, flags, extra=b""):
        self.count += 1
        head = hashlib.sha256(b"testserver").digest() + bytes([flags])
        return head + self.count.to_bytes(4, "big") + extra

    def create(self, options):
        point = self.key.public_key().public_numbers()
        cose = {
            1: 2,
            3: -7,
            -1: 1,
            -2: point.x.to_bytes(32, "big"),
            -3: point.y.to_bytes(32, "big"),
        }
        attested = (
            bytes(16) + len(self.id).to_bytes(2, "big") + self.id + cbor2.dumps(cose)
        )
        auth = self.data(0x45, attested)
        obj = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(self.client("webauthn.create", options)),
                "attestationObject": b64(obj),
            },
        }

    def get(self, options):
        client = self.client("webauthn.get", options)
        auth = self.data(self.flags)
        signature = self.key.sign(
            auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(client),
                "authenticatorData": b64(auth),
                "signature": b64(signature),
            },
        }


def post(client, path, body=None, headers=None, expect=200):
    answer = client.post(path, json=body or {}, headers={**PAGE, **(headers or {})})
    assert answer.status_code == expect, answer.text
    return answer.json()


def register(client, headers, device):
    options = post(client, "/passkeys/register/options", headers=headers)
    body = {"credential": device.create(options), "label": "laptop"}
    return post(client, "/passkeys/register/verify", body, headers)["recovery_codes"]


def sign_in(client, sandbox, device):
    who = {"sandbox_id": sandbox, "name": "sam"}
    options = post(client, "/passkeys/login/options", who)
    body = {**who, "credential": device.get(options)}
    return post(client, "/passkeys/login/verify", body)["api_key"]


SOCKETS: list = []


@pytest.fixture(autouse=True)
def hang_up(client):
    """Close the pages before the server stops, or it waits for them."""
    yield
    while SOCKETS:
        SOCKETS.pop().__exit__(None, None, None)


def join(client, sandbox, key):
    socket = client.websocket_connect("/stream")
    ws = socket.__enter__()
    SOCKETS.append(ws)
    ws.send_json(
        {
            "sandbox_id": sandbox,
            "name": "sam",
            "human": True,
            "api_key": key,
            "signer": "A" * 43 + "=",
        }
    )
    return {"Authorization": ws.receive_json()["authorization"]}


def test_sign_in_confirm_sign_out_and_recovery(client):
    made, headers = room(client)
    device = Authenticator()
    codes = register(client, headers, device)
    assert len(codes) == 8
    sandbox = made["sandbox_id"]
    token = sign_in(client, sandbox, device)
    assert token.startswith("cms_")
    session = join(client, sandbox, token)
    assert client.get("/passkeys/devices", headers=session).status_code == 200

    # A risky action needs the passkey again.
    new = {"name": "bot", "role": "worker"}
    risky = {**session, "X-Owner": made["owner"]}
    assert client.post("/keys", json=new, headers=risky).status_code == 403
    asked = {"detail": passkeys.CONFIRM}
    leaked = {"text": made["api_key"]}
    for path, body in (("/invitations", new), ("/secrets/replace", leaked)):
        assert client.post(path, json=body, headers=risky).json() == asked
    # A touch without fingerprint, face or PIN is not enough.
    device.flags = 0x01
    options = post(client, "/passkeys/confirm/options", headers=session)
    body = {"credential": device.get(options)}
    post(client, "/passkeys/confirm/verify", body, session, expect=401)
    device.flags = 0x05
    options = post(client, "/passkeys/confirm/options", headers=session)
    post(
        client, "/passkeys/confirm/verify", {"credential": device.get(options)}, session
    )
    assert client.post("/keys", json=new, headers=risky).status_code == 200

    [active] = client.get("/passkeys/devices", headers=session).json()["sessions"]
    assert active["this"]
    client.delete("/passkeys/sessions/" + active["id"], headers=session)
    assert client.get("/passkeys/devices", headers=session).status_code == 401

    again = {"sandbox_id": sandbox, "name": "sam", "code": codes[0]}
    assert post(client, "/passkeys/recover", again)["api_key"].startswith("cms_")
    post(client, "/passkeys/recover", again, expect=401)


def test_an_idle_session_ends_and_others_work_as_before(client):
    made, headers = room(client)
    device = Authenticator()
    register(client, headers, device)
    session = join(
        client, made["sandbox_id"], sign_in(client, made["sandbox_id"], device)
    )
    with server.store.connect() as db:
        db.execute("update web_sessions set used=now()-interval '13 hours'")
    assert client.get("/passkeys/devices", headers=session).status_code == 401
    other, plain = room(client)
    path = "/keys"
    risky = {**plain, "X-Owner": other["owner"]}
    assert client.post(path, json={"name": "bot"}, headers=risky).status_code == 200


def test_owner_recovery_ends_the_passkeys_of_the_member(client):
    """Recovery revokes the member, and with them every way to sign in."""
    made = client.post("/sandboxes", json={"name": "sam", "security": "key"}).json()
    # The page is closed again before the server stops.
    headers = join(client, made["sandbox_id"], made["api_key"])
    register(client, headers, Authenticator())
    body = {
        "sandbox_id": made["sandbox_id"],
        "owner": made["owner"],
        "action": "recover",
        "name": "sam",
    }
    assert client.post("/admin", json=body).status_code == 200
    with server.store.connect() as db:
        assert db.execute("select count(*) from passkeys").fetchone() == (0,)


def test_a_stolen_key_cannot_make_an_agent_with_rights(client):
    """Changing an agent asked for the passkey, and making a new one did not."""
    _made, headers = room(client)
    register(client, headers, Authenticator())
    agent = {"name": "helper", "permissions": ["task.execute"], "shared": True}
    answer = client.post("/agents", json=agent, headers=headers)
    assert answer.status_code == 403
    assert answer.json() == {"detail": passkeys.CONFIRM}


def test_a_stolen_key_cannot_give_an_agent_a_tool(client):
    _made, headers = room(client)
    register(client, headers, Authenticator())
    enable = {"enabled": True, "side_effect": False, "version": "1"}
    grant = {"agent": str(uuid.uuid4()), "version": "1", "skip_approval": True}
    for path, body in (("", enable), ("/grants", grant)):
        address = "/tools/registry/mcp.x.y" + path
        answer = client.put(address, json=body, headers=headers)
        assert answer.json() == {"detail": passkeys.CONFIRM}


def test_a_recovery_code_cannot_be_guessed_from_a_backup(client):
    """Only a digest is stored, so the code itself needs enough random bits."""
    _made, headers = room(client)
    for code in register(client, headers, Authenticator()):
        assert len(bytes.fromhex(code)) * 8 >= 80
