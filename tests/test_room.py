import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "nested" / "db"))
    with TestClient(server.app) as c:
        yield c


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
