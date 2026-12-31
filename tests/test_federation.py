import hashlib
import secrets
import time

import pytest
from fastapi import HTTPException
from test_room import key_join

import server
from missions import federation as fed


def test_reject_gap_and_conflicting_replay():
    item = fed.Item(
        seq=2,
        seen=0,
        mission="a" * 32,
        revision=1,
        text="Hi",
        digest=hashlib.sha256(b"Hi").hexdigest(),
    )
    page = fed.Batch(end=2, head=2, items=[item], withdrawn=[])
    fed.validate_page(page, 1, 0)
    for after in [0, 2, 3]:
        with pytest.raises(HTTPException):
            fed.validate_page(page, after, 0)
    changes: list[dict[str, object]] = [{"digest": "a" * 64}, {"seq": 1}, {"seen": 1}]
    for change in changes:
        page.items = [item.model_copy(update=change)]
        with pytest.raises(HTTPException):
            fed.validate_page(page, 1, 0)


def test_peer_policy_and_replay(client, monkeypatch):
    room = client.post("/sandboxes", json={"security": "key", "name": "Admin"}).json()
    with client.websocket_connect("/stream") as ws:
        h, _ = key_join(ws, room, "Admin", room["api_key"], True)
        auth = {**h, "X-Owner": room["owner"]}

        def command(name, **body):
            return client.post("/federation/" + name, headers=auth, json=body)

        monkeypatch.delenv("MESH_PEER_PORT", raising=False)
        assert command("open").status_code == 503
        monkeypatch.setenv("MESH_PEER_PORT", "9798")
        secret = secrets.token_hex(32)
        monkeypatch.setenv("MESH_PEER_SECRET", secret)
        assert client.get("/federation", headers=h).status_code == 403
        local = command("open").raise_for_status().json()["local"]
        assert command("pair", remote=local).status_code == 409
        remote = "a" * 32
        assert command("pair", remote=remote).is_success

        def pull(source, nonce):
            query = fed.Pull(
                source=source, target=local, after=0, nonce=nonce, at=int(time.time())
            )
            signature = fed.tag(secret.encode(), "pull", fed.wire(query))
            return client.post(
                "/peer/v1/pull",
                json=query.model_dump(),
                headers={"X-Mesh-Tag": signature},
            )

        with monkeypatch.context() as ctx:
            ctx.setenv("MESH_PEER_SECRET", secrets.token_hex(32))
            assert pull(remote, "a" * 32).status_code == 403
        with monkeypatch.context() as ctx:
            ctx.setattr(
                server.policy,
                "check",
                lambda actor, action, room: action != "peer.manage",
            )
            assert pull(remote, "a" * 32).status_code == 403
        assert pull("b" * 32, "a" * 32).status_code == 403
        assert pull(remote, "a" * 32).is_success
        assert pull(remote, "a" * 32).status_code == 409

        def upload(name, restricted, base=0):
            return (
                client.post(
                    "/files",
                    headers={
                        **h,
                        "X-Filename": name,
                        "X-Restricted": str(restricted),
                        "X-Base": str(base),
                    },
                    content="date,place,local_time\n2027-06-12,garden,09:00",
                )
                .raise_for_status()
                .json()["id"]
            )

        a = upload("a.csv", False)
        b = upload("b.csv", True)
        c = upload("c.csv", False)

        def notice(key, files):
            s = (
                client.post("/missions", headers=h, json={"key": key, "sources": files})
                .raise_for_status()
                .json()
            )
            s = (
                client.post(
                    "/missions/" + s["id"],
                    headers=h,
                    json={"action": "verify", "revision": s["revision"]},
                )
                .raise_for_status()
                .json()
            )
            return {
                "mission": s["id"],
                "digest": s["digest"],
                "remote": remote,
                "seen": 0,
                "previous": 0,
            }

        assert command("publish", **notice("restricted", [a, b])).status_code == 403
        allowed = notice("permitted", [a, c])
        assert command("publish", **{**allowed, "remote": "b" * 32}).status_code == 409
        assert command("publish", **allowed).is_success
        assert command("publish", **allowed).status_code == 409
        assert pull(remote, "b" * 32).json()["items"][0]["digest"] == allowed["digest"]
        upload("a.csv", False, 1)
        batch = pull(remote, "c" * 32).json()
        assert batch["withdrawn"] == [1] and batch["items"] == [None]
        with server.store.connect() as db:
            db.execute("update peer_links set expires=now()")
        assert pull(remote, "d" * 32).status_code == 403
        assert command("sync").status_code == 409


def test_paginated_withdrawals(client, monkeypatch):
    room = client.post("/sandboxes", json={"security": "key", "name": "Admin"}).json()
    with client.websocket_connect("/stream") as ws:
        h, _ = key_join(ws, room, "Admin", room["api_key"], True)
        auth = {**h, "X-Owner": room["owner"]}
        monkeypatch.setenv("MESH_PEER_PORT", "9798")
        monkeypatch.setenv("MESH_PEER_SECRET", secrets.token_hex(32))
        client.post("/federation/open", headers=auth).raise_for_status()
        client.post(
            "/federation/pair", headers=auth, json={"remote": "b" * 32}
        ).raise_for_status()

        def sync():
            return client.post("/federation/sync", headers=auth)

        def request(query):
            end = min(18, query.after + fed.PAGE)
            return fed.Batch(
                end=end,
                head=18,
                items=[None] * (end - query.after),
                withdrawn=list(range(1, end + 1)),
            )

        monkeypatch.setattr(fed, "request_page", request)
        first = sync().raise_for_status().json()
        assert first["received"] == 16 and first["more"]
        final = sync().raise_for_status().json()
        assert final["received"] == 18 and not final["more"] and not final["theirs"]
        assert sync().json() == final

        def close_during_request(query):
            client.post("/federation/close", headers=auth).raise_for_status()
            return request(query)

        monkeypatch.setattr(fed, "request_page", close_during_request)
        assert sync().status_code == 409
        with server.store.connect() as db:
            assert db.execute("select count(*) from peer_items").fetchone() == (0,)
