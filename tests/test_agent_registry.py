from test_membership import apply, create, key_join


def test_agent_identity_sharing_and_credential_boundaries(client):
    room = create(client)
    application = apply(client, room, "Member")
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as member,
        client.websocket_connect("/stream") as worker,
    ):
        owner_headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        client.post(
            f"/membership/requests/{application['id']}",
            headers=owner_headers,
            json={"action": "approve"},
        ).raise_for_status()
        member_headers, _ = key_join(
            member, room, "Member", application["api_key"], True
        )
        worker_key = (
            client.post(
                "/keys",
                json={"name": "Worker"},
                headers={**owner_headers, "X-Owner": room["owner"]},
            )
            .raise_for_status()
            .json()["api_key"]
        )
        worker_headers, _ = key_join(worker, room, "Worker", worker_key, False)
        body = {
            "name": "Ada",
            "provider": "openai",
            "instructions": "Private instructions",
            "model": "a",
        }
        agent = (
            client.post("/agents", headers=owner_headers, json=body)
            .raise_for_status()
            .json()
        )
        path = "/agents/" + agent["id"]
        assert client.get("/agents", headers=member_headers).json() == []
        assert (
            client.put(
                path, headers=member_headers, json={**body, "revision": 1}
            ).status_code
            == 404
        )
        assert (
            client.post("/agents", headers=worker_headers, json=body).status_code == 403
        )
        client.put(
            path + "/credential",
            headers={**owner_headers, "X-Provider-Key": "synthetic-provider-key"},
        ).raise_for_status()
        edit = {**body, "revision": 1, "model": "b", "shared": True}
        updated = (
            client.put(path, headers=owner_headers, json=edit).raise_for_status().json()
        )
        assert updated["id"] == agent["id"]
        assert updated["credential_configured"] and updated["model"] == "b"
        public = client.get("/agents", headers=member_headers).json()[0]
        assert public["id"] == agent["id"] and "instructions" not in public
        assert "credential_configured" not in public
        assert client.put(path, headers=owner_headers, json=edit).status_code == 409
        edit.update(revision=2, provider="external")
        updated = (
            client.put(path, headers=owner_headers, json=edit).raise_for_status().json()
        )
        assert not updated["credential_configured"]
        client.put(
            path + "/worker",
            headers={**owner_headers, "X-Worker-Key": worker_key},
            json={"name": "Worker"},
        ).raise_for_status()
        assert (
            client.post(path + "/heartbeat", headers=member_headers).status_code == 404
        )
        client.post(path + "/heartbeat", headers=worker_headers).raise_for_status()
        assert (
            client.get("/agents", headers=member_headers).json()[0]["status"]
            == "available"
        )
        client.post(
            "/keys/revoke",
            headers={**owner_headers, "X-Owner": room["owner"]},
            json={"name": "Worker"},
        ).raise_for_status()
        assert (
            client.get("/agents", headers=member_headers).json()[0]["status"]
            == "offline"
        )
