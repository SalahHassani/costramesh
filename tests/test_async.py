from concurrent.futures import ThreadPoolExecutor


def join(ws, room):
    ws.send_json(
        {"sandbox_id": room["sandbox_id"], "name": "Alex", "capabilities": ["tasks"]}
    )
    h = {"Authorization": ws.receive_json()["authorization"]}
    ws.receive_json()
    return h


def test_partial_reconnect(client):
    room = client.post("/sandboxes").json()
    with client.websocket_connect("/stream") as ws:
        h = join(ws, room)

        def command(action, value, item, key):
            ws.send_json(
                {
                    "action": action,
                    "value": value,
                    "id": item.get("id", ""),
                    "revision": item.get("revision", 0),
                    "key": key,
                }
            )
            return ws.receive_json()

        def step(action, value, item):
            assert command(action, value, item, action)["type"] == "ack"
            return ws.receive_json()["items"][0]

        task = step("create", "work", {})
        task = step("claim", "", task)
        path = "/wait/task?task_id=" + task["id"]
        first = client.get(path, headers=h).json()
        second = client.get(path + "&after=" + str(first["cursor"]), headers=h)
        cursor = second.json()["cursor"]
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(
                client.get, path + "&after=" + str(cursor) + "&seconds=2", headers=h
            )
            partial = step("progress", "50 First pass", task)
            assert result.result().json()["task"]["partial"] == "First pass"
        assert command("progress", "50 First pass", task, "progress")["type"] == "ack"
        assert command("progress", "20 Earlier", partial, "back")["type"] == "error"
        step("submit", "Finished", partial)
    with client.websocket_connect("/stream") as ws:
        h = join(ws, room)
        for action in ["progress", "submit"]:
            event = client.get(
                path + "&seconds=0&after=" + str(cursor), headers=h
            ).json()
            assert event["action"] == action
            cursor = event["cursor"]
        assert (
            client.get(path + "&seconds=0&after=" + str(cursor), headers=h).json()
            is None
        )
    with client.websocket_connect("/stream") as ws:
        other = join(ws, client.post("/sandboxes").json())
        assert client.get(path + "&seconds=0", headers=other).json() is None


def test_wake_subscription_revoke(client, monkeypatch):
    import secrets

    from test_room import key_join

    import server

    monkeypatch.setenv("MESH_WAKE_PORT", "9199")
    monkeypatch.setenv("MESH_WAKE_SECRET", secrets.token_hex(32))
    room = client.post("/sandboxes", json={"security": "key", "name": "Admin"}).json()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
    ):
        h, _ = key_join(a, room, "Admin", room["api_key"], True)
        auth = {**h, "X-Owner": room["owner"]}
        assert client.post("/wake", headers=h).status_code == 403
        key = client.post("/keys", headers=auth, json={"name": "Bot"}).json()["api_key"]
        worker, _ = key_join(b, room, "Bot", key)
        first = client.post("/wake", headers=worker).raise_for_status().json()
        assert client.post("/wake", headers=worker).json() == first
        client.post(
            "/plan", headers=h, json={"workers": ["Bot"], "goal": "Demo"}
        ).raise_for_status()
        with server.store.connect() as db:
            assert db.execute("select count(*) from wake_queue").fetchone() == (3,)
        client.post(
            "/keys/revoke", headers=auth, json={"name": "Bot"}
        ).raise_for_status()
        with server.store.connect() as db:
            assert db.execute("select count(*) from wake_queue").fetchone() == (0,)
        assert client.get("/wait/task?seconds=0", headers=worker).status_code == 401


def test_read_connections_end_transactions(client):
    import pytest

    import server

    with server.store.read_transaction() as first:
        assert first.execute("select 1").fetchone() == (1,)
    assert first.info.transaction_status.name == "IDLE"
    with pytest.raises(RuntimeError), server.store.read_transaction() as second:
        assert first is second
        raise RuntimeError("Simulate failed authorization")
    assert first.closed
    with server.store.read_transaction() as third:
        assert third is not first
    server.store.close_idle()
    assert third.closed
