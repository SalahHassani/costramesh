from test_membership import apply, create, key_join


def test_private_conversations_and_published_knowledge(client):
    room = create(client)
    application = apply(client, room, "Member")
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as member,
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
        agent = (
            client.post("/agents", headers=owner_headers, json={"name": "Ada"})
            .raise_for_status()
            .json()
        )
        thread = (
            client.post(
                "/conversations",
                headers=owner_headers,
                json={"title": "Notes", "agents": [agent["id"]]},
            )
            .raise_for_status()
            .json()
        )
        path = f"/conversations/{thread['id']}/messages"
        first = (
            client.post(
                path,
                headers=owner_headers,
                json={"key": "1", "text": "Private message"},
            )
            .raise_for_status()
            .json()
        )
        second = (
            client.post(
                path, headers=owner_headers, json={"key": "1", "text": "Duplicate"}
            )
            .raise_for_status()
            .json()
        )
        assert first == second
        assert client.get(path, headers=member_headers).status_code == 404
        assert [
            row["text"] for row in client.get(path, headers=owner_headers).json()
        ] == ["Private message"]
        assert (
            client.get(
                path, headers=owner_headers, params={"after": first["cursor"]}
            ).json()
            == []
        )

        private = (
            client.post(
                "/knowledge",
                headers=owner_headers,
                json={
                    "title": "Private meeting",
                    "content": "Keep these notes private",
                },
            )
            .raise_for_status()
            .json()
        )
        assert (
            client.get(
                f"/knowledge/{private['id']}/versions", headers=member_headers
            ).status_code
            == 404
        )
        file = (
            client.post(
                "/files",
                headers={**owner_headers, "X-Filename": "source.txt"},
                content=b"source",
            )
            .raise_for_status()
            .json()
        )
        source = {"file": file["id"], "version": file["version"]}
        entry_body = {
            "title": "SQLite timing",
            "content": "Measured restart time",
            "visibility": "sandbox",
            "evidence": [source],
        }
        shared = (
            client.post("/knowledge", headers=owner_headers, json=entry_body)
            .raise_for_status()
            .json()
        )
        shared_path = f"/knowledge/{shared['id']}"
        found = (
            client.get("/knowledge", headers=member_headers, params={"q": "SQLite"})
            .raise_for_status()
            .json()
        )
        assert [entry["id"] for entry in found] == [shared["id"]]
        assert found[0]["evidence"] == [source]
        update = {
            "version": 1,
            "title": "PostgreSQL timing",
            "content": "Updated measurements",
        }
        client.put(shared_path, headers=owner_headers, json=update).raise_for_status()
        assert (
            client.put(shared_path, headers=owner_headers, json=update).status_code
            == 409
        )
        assert (
            client.get(
                "/knowledge", headers=member_headers, params={"q": "SQLite"}
            ).json()
            == []
        )
        versions = client.get(shared_path + "/versions", headers=member_headers).json()
        assert [version["version"] for version in versions] == [2, 1]
