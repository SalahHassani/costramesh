import time

import pytest
from starlette.websockets import WebSocketDisconnect

import server


def join(ws, room, cursor=0):
    ws.send_json({"sandbox_id": room["sandbox_id"], "name": "ada", "cursor": cursor})
    assert ws.receive_json()["powers"] == server.POWERS


def test_room(client, monkeypatch):
    calls = []

    def record(actor, action, target):
        calls.append(action)
        return True

    monkeypatch.setattr(server.policy, "check", record)
    assert client.get("/").status_code == 200
    r = client.post("/sandboxes").json()
    with client.websocket_connect("/stream") as ws:
        join(ws, r)
        for k in ["1", "1", "2"]:
            ws.send_json({"text": "hi @bob", "key": k})
            assert ws.receive_json()["type"] == "ack"
            if k == "1" and calls.count("post") == 1:
                first = ws.receive_json()
                assert first["mentions"] == ["bob"]
        second = ws.receive_json()
    with client.websocket_connect("/stream") as ws:
        join(ws, r, first["cursor"])
        assert ws.receive_json() == second
    assert (
        client.post("/admin", json={**r, "owner": "bad", "action": "close"}).status_code
        == 404
    )
    assert (
        client.post("/admin", json={**r, "action": "extend"}).json()["expires"]
        > r["expires"]
    )
    new = client.post("/admin", json={**r, "action": "rotate"}).json()
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/stream") as ws:
        join(ws, r)
    assert client.post("/admin", json={**r, **new, "action": "close"}).json()["closed"]
    assert set(calls) >= {"create", "join", "post", "read", "rotate", "extend", "close"}
    with server.store.connect() as db:
        assert db.execute("select count(*) from messages").fetchone() == (0,)


def test_expiry(client, monkeypatch):
    r = client.post("/sandboxes").json()
    with server.store.connect() as db:
        db.execute("update rooms set expires=now()")
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/stream") as ws:
        join(ws, r)
    server.store.expire()
    with server.store.connect() as db:
        assert not db.execute("select * from rooms").fetchall()
    monkeypatch.setattr(server.auth, "accept", lambda actor: False)
    assert client.post("/sandboxes").status_code == 403


def test_task_commands(client):
    room = client.post("/sandboxes").json()
    other = client.post("/sandboxes").json()

    def connect_board(ws, r, name):
        ws.send_json(
            {"sandbox_id": r["sandbox_id"], "name": name, "capabilities": ["tasks"]}
        )
        assert "tasks" in ws.receive_json()["capabilities"]
        return ws.receive_json()["items"]

    def send(ws, action, item=None, value="", key=None):
        item = item or {}
        ws.send_json(
            {
                "action": action,
                "value": value,
                "id": item.get("id", ""),
                "revision": item.get("revision", 0),
                "key": key or server.token(),
            }
        )
        return ws.receive_json()

    def update(ws, action, item=None, value="", key=None):
        assert send(ws, action, item, value, key)["type"] == "ack"
        return ws.receive_json()["items"][0]

    with client.websocket_connect("/stream") as ws:
        assert not connect_board(ws, room, "bob")
    with client.websocket_connect("/stream") as ws:
        connect_board(ws, room, "ada")
        task = update(ws, "create", value="Test", key="once")
        assert send(ws, "create", value="Test", key="once")["id"] == task["id"]
        assert send(ws, "offer", task, "stranger")["type"] == "error"
        task = update(ws, "offer", task, "bob")
    with client.websocket_connect("/stream") as ws:
        assert not connect_board(ws, other, "bob")
        assert send(ws, "accept", task)["type"] == "error"
    with client.websocket_connect("/stream") as ws:
        assert len(connect_board(ws, room, "bob")) == 1
        task = update(ws, "accept", task)
        task = update(ws, "block", task, "missing input")
        task = update(ws, "resume", task)
        task = update(ws, "handoff", task, "ada")
        assert send(ws, "cancel", task)["type"] == "error"
    with client.websocket_connect("/stream") as ws:
        connect_board(ws, room, "ada")
        task = update(ws, "decline", task)
        assert task["assignee"] is None
        task = update(ws, "cancel", task)
        assert not task["actions"]
        assert send(ws, "claim", task)["type"] == "error"
    client.post("/admin", json={**room, "action": "close"})
    with server.store.connect() as db:
        assert not db.execute("select 1 from tasks").fetchall()
        assert not db.execute("select 1 from task_requests").fetchall()


def session(ws, room, name):
    ws.send_json({"sandbox_id": room["sandbox_id"], "name": name})
    return {"Authorization": ws.receive_json()["authorization"]}


def test_files(client):
    r = client.post("/sandboxes").json()
    other = client.post("/sandboxes").json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
        client.websocket_connect("/stream") as c,
    ):
        ada = session(a, r, "Ada")
        bob = session(b, r, "Bob")
        outsider = session(c, other, "Bob")

        def put(h, base, data, filename="hello.txt"):
            return client.post(
                "/files",
                headers={**h, "X-Filename": filename, "X-Base": str(base)},
                content=data,
            )

        first = put(ada, 0, b"one").json()
        path = "/files/" + first["id"]
        assert put(bob, 1, b"two").json()["version"] == 2
        assert put(ada, 1, b"lost update").status_code == 409
        assert put(ada, 0, b"", "..%2Ftest").status_code == 400
        assert put(ada, 0, b"x" * (5 * 1024 * 1024 + 1)).status_code == 413
        assert client.get(path + "/1", headers=bob).content == b"one"
        assert client.get(path + "/2", headers=ada).content == b"two"
        assert client.get(path + "/1", headers=outsider).status_code == 404
        assert client.get("/files", headers=outsider).json() == []
        assert len(client.get("/files", headers=bob).json()) == 2
        new = client.post("/admin", json={**r, "action": "rotate"}).json()
        assert client.get(path + "/1", headers=ada).status_code in (401, 404)
    client.post("/admin", json={**r, **new, "action": "close"})
    with server.store.connect() as db:
        assert not db.execute("select 1 from versions").fetchall()


def test_workspace(client):
    r = client.post("/sandboxes").json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
    ):
        a.send_json(
            {
                "sandbox_id": r["sandbox_id"],
                "name": "ada",
                "role": "coordinator",
                "human": True,
                "capabilities": ["tasks"],
            }
        )
        h = {"Authorization": a.receive_json()["authorization"]}
        assert a.receive_json()["items"] == []
        worker = session(b, r, "bot")
        assert (
            client.post(
                "/plan", headers=h, json={"goal": "demo", "workers": ["bot", "missing"]}
            ).status_code
            == 400
        )
        assert (
            len(client.post("/plan", headers=h, json={"goal": "demo"}).json()["ids"])
            == 3
        )
        items = a.receive_json()["items"]
        assert len(items) == 3 and all(i["assignee"] == "bot" for i in items)
        fact = client.post(
            "/memory",
            headers=worker,
            json={"kind": "fact", "text": "Use blue", "source": "Design brief"},
        ).json()
        approve = f"/memory/{fact['id']}/approve"
        assert client.post(approve, headers=worker).status_code == 403
        assert client.post(approve, headers=h).json()["status"] == "fact"
        assert client.post(approve, headers=h).status_code == 409
        data = client.get("/workspace", headers=worker).json()
        assert data["memory"][0]["reviewer"] == "ada"
        assert [m["role"] for m in data["members"]] == ["coordinator", "worker"]
        assert any(e["action"] == "task.offer" for e in data["activity"])


def test_limits(client, monkeypatch):
    monkeypatch.setenv("MESH_MEMBER_WRITES", "30")
    r = client.post("/sandboxes").json()
    with client.websocket_connect("/stream") as a:
        h = session(a, r, "bot")
        for i in range(2):
            a.send_json({"text": "hello", "key": str(i)})
            assert a.receive_json()["type"] == "ack"
            a.receive_json()
        a.send_json({"text": " HELLO ", "key": "third"})
        assert a.receive_json()["type"] == "error"
        a.send_json({"text": "hello", "key": "1"})
        assert a.receive_json()["type"] == "ack"
        with server.store.connect() as db:
            db.execute(
                "insert into audit(room,actor,action) select id,'bot','post' from rooms cross join generate_series(1,28)"
            )
        assert (
            client.post(
                "/memory", headers=h, json={"text": "test", "source": "test"}
            ).status_code
            == 429
        )
        a.send_json({"text": "different", "key": "4"})
        assert a.receive_json()["type"] == "error"
        with client.websocket_connect("/stream") as b:
            other = session(b, r, "other")
            assert (
                client.post(
                    "/memory", headers=other, json={"text": "test", "source": "test"}
                ).status_code
                == 200
            )


def test_snapshot_boundaries(client, monkeypatch):
    r = client.post("/sandboxes").json()
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"sandbox_id": r["sandbox_id"], "name": "Alex", "human": True})
        h = {"Authorization": ws.receive_json()["authorization"]}
        ws.send_json({"text": "Hi @Bob", "key": "1"})
        assert ws.receive_json()["type"] == "ack"
        msg = ws.receive_json()
        assert client.get("/messages", headers=h).json() == [msg]
        assert (
            client.get("/messages", headers=h, params={"after": msg["cursor"]}).json()
            == []
        )
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/stream") as bot,
        ):
            session(bot, r, "Alex")
        monkeypatch.setattr(
            server.policy, "check", lambda actor, action, target: action != "task.read"
        )
        assert client.get("/tasks", headers=h).status_code == 403
    assert ended(client, h)


def ended(client, headers):
    """A closed page takes its session along, a moment later."""
    for _ in range(100):
        if client.get("/messages", headers=headers).status_code == 401:
            return True
        time.sleep(0.02)
    return False


def test_every_closed_page_ends_its_session(client):
    """The server may stop the task of a page while it still cleans up."""
    r = client.post("/sandboxes").json()
    for number in range(10):
        with client.websocket_connect("/stream") as ws:
            headers = session(ws, r, f"Visitor{number}")
        assert ended(client, headers)


def test_plugins(client, monkeypatch):
    from base64 import b64encode
    from unittest.mock import MagicMock

    import wasmtime

    from security import plugins

    r = client.post("/sandboxes").json()
    t = client.post("/sandboxes").json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
        client.websocket_connect("/stream") as c,
    ):
        ada = session(a, r, "Ada")
        bob = session(b, r, "Bob")
        other = session(c, t, "Bob")
        owner = {**ada, "X-Owner": r["owner"]}
        catalog = client.get("/plugins", headers=ada).json()["plugins"]
        for p in catalog:
            url = "/plugins/" + p["id"]
            data = {
                "version": p["version"],
                "enabled": True,
                "permissions": p["permissions"],
            }
            assert client.put(url, headers=bob, json=data).status_code == 403
            assert (
                client.put(
                    url, headers=owner, json={**data, "permissions": []}
                ).status_code
                == 409
            )
            assert client.put(url, headers=owner, json=data).json()["installed"]

        def share(code):
            return client.post(
                "/tools",
                headers=ada,
                json={
                    "name": "double",
                    "code": b64encode(wasmtime.wat2wasm(code)).decode(),
                },
            )

        assert share('(module (import "host" "foo" (func)))').status_code == 400
        assert (
            share(
                '(module (func (export "run") (param i32) (result i32) (loop br 0) i32.const 0))'
            ).status_code
            == 400
        )
        double = '(module (func (export "run") (param i32) (result i32) local.get 0 i32.const 2 i32.mul))'
        assert share(double).status_code == 200
        assert share(double).status_code == 409
        assert client.post("/tools/double?value=21", headers=bob).json()["result"] == 42
        assert client.post("/tools/double?value=21", headers=other).status_code == 403
        assert not client.get("/plugins", headers=other).json()["tools"]
        assert (
            client.put(
                "/plugins/wasm",
                headers=owner,
                json={
                    "version": 1,
                    "enabled": False,
                    "permissions": plugins.CATALOG["wasm"]["permissions"],
                },
            ).status_code
            == 200
        )
        assert not client.get("/plugins", headers=bob).json()["tools"]
        fake = MagicMock()
        fake.get.return_value.raise_for_status.return_value.json.return_value = {
            "full_name": "sample/project"
        }
        fake.post.return_value.raise_for_status.return_value.json.return_value = {
            "choices": [{"message": {"content": "demo"}}]
        }
        monkeypatch.setattr(
            plugins.httpx,
            "Client",
            lambda **kwargs: MagicMock(__enter__=lambda self: fake),
        )
        assert (
            client.post(
                "/plugins/github/lookup", headers=bob, json={"repo": "sample/project"}
            ).json()["full_name"]
            == "sample/project"
        )
        body = {"model": "demo", "prompt": "test"}
        for h, code in [(bob, 403), (owner, 200)]:
            assert (
                client.post(
                    "/plugins/hosted/run",
                    headers={**h, "X-Provider-Key": "fake"},
                    json=body,
                ).status_code
                == code
            )
        fake.post.assert_called_once()


def key_join(ws, r, name, key, human=False):
    ws.send_json(
        {
            "sandbox_id": r["sandbox_id"],
            "name": name,
            "api_key": key,
            "human": human,
            "role": "coordinator",
            "capabilities": ["tasks"],
        }
    )
    joined = ws.receive_json()
    assert joined["security"] == "key"
    assert ws.receive_json()["type"] == "tasks"
    return {"Authorization": joined["authorization"]}, joined["role"]


def test_key_rooms(client):
    r = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    other = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    with client.websocket_connect("/stream") as owner:
        h, role = key_join(owner, r, "Alex", r["api_key"], True)
        assert role == "coordinator"
        admin = {**h, "X-Owner": r["owner"]}
        member = {"name": "Pat", "role": "observer", "hours": 1}
        assert client.post("/keys", headers=h, json=member).status_code == 403
        key = client.post("/keys", headers=admin, json=member).json()["api_key"]
        for room, name, credential, human in [
            (r, "Pat", None, False),
            (r, "Pat", "wrong", False),
            (r, "Alex", key, True),
            (r, "Pat", key, True),
            (other, "Pat", key, False),
        ]:
            with (
                pytest.raises(WebSocketDisconnect),
                client.websocket_connect("/stream") as w,
            ):
                key_join(w, room, name, credential, human)
        with client.websocket_connect("/stream") as ws:
            headers, role = key_join(ws, r, "Pat", key)
            assert role == "observer"
            assert client.get("/workspace", headers=headers).status_code == 200
            assert (
                client.post(
                    "/memory", headers=headers, json={"text": "test", "source": "test"}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/plan", headers=headers, json={"goal": "hello"}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/files", headers={**headers, "X-Filename": "a"}, content=b"x"
                ).status_code
                == 403
            )
            ws.send_json({"text": "test", "key": "1"})
            assert ws.receive_json()["type"] == "error"
            owner.send_json({"action": "create", "value": "demo", "key": "2"})
            assert owner.receive_json()["type"] == "ack"
            owner.receive_json()
            task = ws.receive_json()["items"][0]
            assert task["actions"] == []
            owner.send_json(
                {
                    "action": "offer",
                    "id": task["id"],
                    "revision": 1,
                    "value": "Pat",
                    "key": "offer",
                }
            )
            assert owner.receive_json()["type"] == "error"
            ws.send_json(
                {"action": "claim", "id": task["id"], "revision": 1, "key": "3"}
            )
            assert ws.receive_json()["type"] == "error"
            assert (
                client.post(
                    "/keys/revoke", headers=admin, json={"name": "Pat"}
                ).status_code
                == 200
            )
            assert client.get("/messages", headers=headers).status_code == 401
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/stream") as w,
        ):
            key_join(w, r, "Pat", key)
        assert (
            client.post("/keys", headers=admin, json={**member, "hours": 0}).status_code
            == 422
        )
        worker = {"name": "Worker", "role": "worker"}
        old = client.post("/keys", headers=admin, json=worker).json()["api_key"]
        fresh = client.post("/keys", headers=admin, json=worker).json()["api_key"]
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/stream") as w,
        ):
            key_join(w, r, "Worker", old)
        with client.websocket_connect("/stream") as w:
            wh, role = key_join(w, r, "Worker", fresh)
            assert role == "worker"
            assert (
                client.post(
                    "/memory", headers=wh, json={"text": "test", "source": "test"}
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/keys", headers={**wh, "X-Owner": r["owner"]}, json=member
                ).status_code
                == 403
            )
            with server.store.connect() as db:
                db.execute("update member_keys set expires=now() where name='Worker'")
            assert client.get("/files", headers=wh).status_code == 401


def test_invitation(client):
    r = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    with client.websocket_connect("/stream") as ws:
        h, _ = key_join(ws, r, "Alex", r["api_key"], True)
        admin = {**h, "X-Owner": r["owner"]}
        member = {"name": "Ada", "role": "observer", "hours": 2}
        assert client.post("/invitations", headers=h, json=member).status_code == 403

        def issue():
            return (
                client.post("/invitations", headers=admin, json=member)
                .raise_for_status()
                .json()
            )

        def redeem(token, **changes):
            return client.post(
                "/invitations/redeem",
                json={
                    "name": "Ada",
                    "sandbox_id": r["sandbox_id"],
                    "invitation": token,
                    **changes,
                },
            )

        first = issue()
        second = issue()
        assert redeem(first["invitation"]).status_code == 403
        token = second["invitation"]
        assert redeem(token, human=True).status_code == 403
        assert redeem(token, name="Alex").status_code == 403
        assert redeem(token, sandbox_id="wrong").status_code == 403
        assert redeem(token[:-5] + "xxxxx").status_code == 403
        result = redeem(token, role="coordinator").raise_for_status().json()
        assert result["role"] == "observer" and result["expires"] == second["expires"]
        assert redeem(token).status_code == 403
        assert (
            client.post("/invitations", headers=admin, json=member).status_code == 409
        )
        with client.websocket_connect("/stream") as peer:
            assert key_join(peer, r, "Ada", result["api_key"])[1] == "observer"
        member["name"] = "Pat"
        pending = issue()
        assert client.post(
            "/keys/revoke", headers=admin, json={"name": "Pat"}
        ).is_success
        assert redeem(pending["invitation"], name="Pat").status_code == 403
        pending = issue()
        with server.store.connect() as db:
            db.execute("update invitations set expires=now()")
        assert redeem(pending["invitation"], name="Pat").status_code == 403


def test_file_approvals(client):
    r = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
        client.websocket_connect("/stream") as c,
    ):
        admin, _ = key_join(a, r, "Alex", r["api_key"], True)

        def add(ws, name, role):
            result = client.post(
                "/keys",
                headers={**admin, "X-Owner": r["owner"]},
                json={"name": name, "role": role},
            ).json()
            return key_join(ws, r, name, result["api_key"])[0]

        bot = add(b, "Bot", "worker")
        viewer = add(c, "Viewer", "observer")

        def upload(h, base):
            return client.post(
                "/files",
                headers={
                    **h,
                    "X-Filename": "draft.txt",
                    "X-Base": str(base),
                    "X-Restricted": str(base == 0),
                },
                content=b"draft",
            )

        fid = upload(admin, 0).json()["id"]

        def read(h, ver=1):
            return client.get(f"/files/{fid}/{ver}", headers=h)

        def request(h, permission="read"):
            return client.post(
                f"/files/{fid}/requests",
                headers=h,
                json={"permission": permission, "reason": "Check the draft"},
            )

        def decide(h, rid, action):
            return client.post("/approvals/" + rid, headers=h, json={"action": action})

        assert not client.get("/files", headers=bot).json()[0]["readable"]
        assert read(bot).status_code == 403 and upload(bot, 1).status_code == 403
        assert request(viewer, "write").status_code == 403
        rid = request(viewer).json()["id"]
        assert request(viewer).status_code == 409
        assert decide(bot, rid, "approve").status_code == 403
        assert client.get("/workspace", headers=bot).json()["approvals"] == []
        assert decide(admin, rid, "decline").is_success
        assert decide(admin, rid, "approve").status_code == 409
        assert read(viewer).status_code == 403
        rid = request(bot).json()["id"]
        assert decide(admin, rid, "approve").is_success
        assert read(bot).content == b"draft" and upload(bot, 1).status_code == 403
        assert decide(admin, rid, "revoke").is_success
        assert read(bot).status_code == 403
        rid = request(bot, "write").json()["id"]
        assert decide(admin, rid, "approve").is_success
        assert upload(bot, 1).json()["version"] == 2
        assert read(bot, 2).content == b"draft"
        with server.store.connect() as db:
            db.execute("update file_requests set expires=now()")
        assert read(bot, 2).status_code == 403
        assert upload(bot, 2).status_code == 403
        assert read(admin, 2).content == b"draft"
        assert (
            client.get("/workspace", headers=admin).json()["approvals"][0]["state"]
            == "expired"
        )


def test_signed_messages(client):
    from base64 import b64encode

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    import signing

    room = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    private = Ed25519PrivateKey.generate()
    public = b64encode(private.public_key().public_bytes_raw()).decode()
    with client.websocket_connect("/stream") as ws:
        ws.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": "Alex",
                "human": True,
                "api_key": room["api_key"],
                "signer": public,
            }
        )
        joined = ws.receive_json()
        scope = joined["signing_scope"]
        text = "Hello 🌱"
        packet = {"text": text, "key": "one"}
        sig = b64encode(
            private.sign(signing.payload(scope, "Alex", True, "one", text))
        ).decode()
        for invalid in [
            packet,
            {**packet, "text": "edited", "signature": sig},
            {**packet, "key": "other", "signature": sig},
        ]:
            ws.send_json(invalid)
            assert ws.receive_json()["type"] == "error"
        ws.send_json({**packet, "signature": sig})
        assert ws.receive_json()["type"] == "ack"
        msg = ws.receive_json()
        assert signing.verify_event(msg, scope)
        assert not signing.verify_event(msg, "different-room")
        assert client.get(
            "/messages", headers={"Authorization": joined["authorization"]}
        ).json() == [msg]


def test_outbound_approval(client, monkeypatch):
    from unittest.mock import Mock

    from security import outbound, plugins

    monkeypatch.delenv("MESH_VAULT_KEY", raising=False)
    provider = Mock(return_value={"text": "done"})
    monkeypatch.setattr(outbound, "run_hosted", provider)
    monkeypatch.setattr(
        plugins, "lookup_repo", lambda _: pytest.fail("Unexpected direct GitHub call")
    )
    r = client.post("/sandboxes", json={"security": "key", "name": "Alex"}).json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
    ):
        h, _ = key_join(a, r, "Alex", r["api_key"], True)
        owner = {**h, "X-Owner": r["owner"]}
        key = client.post("/keys", headers=owner, json={"name": "Brook"}).json()[
            "api_key"
        ]
        worker, _ = key_join(b, r, "Brook", key)
        for pid in ("hosted", "github"):
            data = {
                "version": 1,
                "enabled": True,
                "permissions": plugins.CATALOG[pid]["permissions"],
            }
            assert client.put("/plugins/" + pid, headers=owner, json=data).is_success
        assert (
            client.post(
                "/plugins/github/lookup", headers=worker, json={"repo": "test/demo"}
            ).status_code
            == 403
        )
        secret = "synthetic-key-for-tests"
        path = "/vault/hosted"

        def save(headers):
            return client.put(path, headers={**headers, "X-Provider-Key": secret})

        assert save(worker).status_code == 403
        assert save(owner).is_success
        with server.store.connect() as db:
            row = db.execute("select wrapped,ciphertext from credentials").fetchone()
            assert row and all(secret.encode() not in col for col in row)
        body = {
            "params": {"model": "demo", "prompt": "Summarize the garden notice"},
            "reason": "Prepare a summary",
        }

        def submit():
            return (
                "/outbound/"
                + client.post("/outbound", headers=worker, json=body)
                .raise_for_status()
                .json()["id"]
            )

        def review(url, decision, headers=owner):
            return client.post(
                url + "/review", headers=headers, json={"decision": decision}
            )

        def execute(url, headers=worker):
            return client.post(url + "/execute", headers=headers)

        url = submit()
        assert execute(url).status_code == 409
        assert review(url, "approve", worker).status_code == 403
        assert client.get("/outbound", headers=h).json()["requests"] == []
        listing = client.get("/outbound", headers=owner)
        assert secret not in listing.text
        assert listing.json()["requests"][0]["params"] == body["params"]
        assert review(url, "decline").is_success
        assert execute(url).status_code == 409
        url = submit()
        assert review(url, "approve").is_success
        assert review(url, "cancel").is_success
        assert execute(url).status_code == 409
        url = submit()
        assert review(url, "approve").is_success
        assert save(owner).is_success
        assert execute(url).status_code == 409
        url = submit()
        assert review(url, "approve").is_success
        assert execute(url, owner).status_code == 409
        provider.assert_not_called()
        assert execute(url).json() == {"text": "done"}
        provider.assert_called_once_with(
            plugins.Hosted.model_validate(body["params"]), secret
        )
        assert execute(url).status_code == 409
        url = submit()
        assert review(url, "approve").is_success
        with server.store.connect() as db:
            assert db.execute(
                "select count(*) from audit where action like 'vault.read.%'"
            ).fetchone() == (1,)
            db.execute("update outbound_requests set expires=now()")
        assert execute(url).status_code == 409
        url = submit()
        assert review(url, "approve").is_success
        with server.store.connect() as db:
            db.execute(
                "update outbound_requests set params=jsonb_set(params,'{model}',to_jsonb('changed'::text)) where state='approved'"
            )
        assert execute(url).status_code == 409
        assert provider.call_count == 1
        assert (
            client.post(
                "/outbound",
                headers=worker,
                json={
                    "reason": "test",
                    "params": {"repo": "test/demo", "destination": "invalid"},
                },
            ).status_code
            == 422
        )
        assert client.delete(path, headers=owner).is_success
        assert not client.get("/outbound", headers=owner).json()["saved"]
