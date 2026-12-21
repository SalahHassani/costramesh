from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import server


def key_join(ws, room, name, key, human):
    ws.send_json(
        {
            "sandbox_id": room["sandbox_id"],
            "name": name,
            "api_key": key,
            "human": human,
        }
    )
    joined = ws.receive_json()
    assert joined["security"] == "key"
    return {"Authorization": joined["authorization"]}, joined


def create(client, name="Owner"):
    response = client.post(
        "/sandboxes", json={"security": "key", "persistent": True, "name": name}
    ).raise_for_status()
    assert response.headers["Cache-Control"] == "no-store"
    room = response.json()
    assert room["expires"] is None
    return room


def apply(client, room, name):
    return (
        client.post(
            "/membership/requests", json={"code": room["invitation_code"], "name": name}
        )
        .raise_for_status()
        .json()
    )


def status(client, request, key=None):
    return client.post(
        f"/membership/requests/{request['id']}/status",
        json={"api_key": key or request["api_key"]},
    )


def test_review_and_revoke(client):
    assert client.post("/sandboxes", json={"persistent": True}).status_code == 422
    room, other = create(client), create(client, "Other")
    member = apply(client, room, "Member")
    rejected = apply(client, room, "Rejected")
    assert status(client, member).json() == {"state": "requested"}
    assert status(client, member, rejected["api_key"]).status_code == 404
    for key in (room["invitation_code"], member["api_key"]):
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/stream") as ws,
        ):
            key_join(ws, room, "Member", key, True)

    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as outsider,
        client.websocket_connect("/stream") as admitted,
    ):
        headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        cross, _ = key_join(outsider, other, "Other", other["api_key"], True)
        requests = "/membership/requests"
        path = f"{requests}/{member['id']}"
        assert client.get(requests, headers=cross).json() == []
        assert (
            client.post(path, headers=cross, json={"action": "approve"}).status_code
            == 404
        )
        assert {
            item["id"] for item in client.get(requests, headers=headers).json()
        } == {member["id"], rejected["id"]}
        client.post(
            f"{requests}/{rejected['id']}", headers=headers, json={"action": "reject"}
        ).raise_for_status()
        assert status(client, rejected).json() == {"state": "rejected"}
        assert (
            client.post(
                path,
                headers=headers,
                json={
                    "action": "approve",
                    "role": "coordinator",
                },
            ).status_code
            == 422
        )

        def approve():
            return client.post(
                path, headers=headers, json={"action": "approve", "role": "observer"}
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: approve(), range(2)))
        assert sorted(result.status_code for result in outcomes) == [200, 409]
        assert status(client, member).json() == {
            "state": "approved",
            "sandbox_id": room["sandbox_id"],
        }
        member_headers, joined = key_join(
            admitted, room, "Member", member["api_key"], True
        )
        assert joined["role"] == "observer"
        assert client.get("/messages", headers=member_headers).json() == []
        assert client.get(requests, headers=member_headers).status_code == 403
        client.post(
            "/keys/revoke",
            headers={**headers, "X-Owner": room["owner"]},
            json={"name": "Member"},
        ).raise_for_status()
        assert status(client, member).json() == {"state": "revoked"}
        assert client.get("/messages", headers=member_headers).status_code == 401


def test_persistent_mission_and_enrollment_survive_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    with TestClient(server.app) as client:
        room = create(client)
        member = apply(client, room, "Member")
        expired = apply(client, room, "Expired")
        with client.websocket_connect("/stream") as owner:
            headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
            mission = (
                client.post("/missions", headers=headers, json={"key": "start"})
                .raise_for_status()
                .json()
            )
            mission = (
                client.get(f"/missions/{mission['id']}", headers=headers)
                .raise_for_status()
                .json()
            )
        with server.store.connect() as db:
            db.execute(
                "update membership_requests set expires=now() where id=%s",
                (expired["id"],),
            )
            db.execute("update rooms set expires=now() where expires<>'infinity'")
    with TestClient(server.app) as client, client.websocket_connect("/stream") as owner:
        headers, joined = key_join(owner, room, "Owner", room["api_key"], True)
        assert joined["persistent"] is True
        assert (
            client.get(f"/missions/{mission['id']}", headers=headers).json() == mission
        )
        assert status(client, member).json() == {"state": "requested"}
        assert status(client, expired).json() == {"state": "expired"}
        assert (
            client.post(
                f"/membership/requests/{expired['id']}",
                headers=headers,
                json={"action": "approve"},
            ).status_code
            == 409
        )
        code = (
            client.post(
                "/membership/invitation", headers={**headers, "X-Owner": room["owner"]}
            )
            .raise_for_status()
            .json()["invitation_code"]
        )
        assert status(client, member).json() == {"state": "rejected"}
        assert (
            client.post(
                "/membership/requests",
                json={
                    "code": room["invitation_code"],
                    "name": "Other",
                },
            ).status_code
            == 404
        )
        apply(client, {**room, "invitation_code": code}, "Other")
