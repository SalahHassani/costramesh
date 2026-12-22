import time

from test_membership import apply, create, key_join


def wait_summary(client, headers):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        summary = (
            client.get("/knowledge/summary", headers=headers).raise_for_status().json()
        )
        if not summary["dirty"]:
            return summary
        time.sleep(0.06)
    raise AssertionError("Knowledge summary remained dirty.")


def test_scoped_retrieval_review_and_structured_conflicts(client):
    room = create(client)
    application = apply(client, room, "Member")
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as member,
    ):
        headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        client.post(
            f"/membership/requests/{application['id']}",
            headers=headers,
            json={
                "action": "approve",
            },
        ).raise_for_status()
        peer, _ = key_join(member, room, "Member", application["api_key"], True)

        def publish(title, day, visibility="sandbox"):
            return (
                client.post(
                    "/knowledge",
                    headers=headers,
                    json={
                        "title": title,
                        "content": "The project has a scheduled public release date.",
                        "visibility": visibility,
                        "language": "en",
                        "details": {
                            "category": "deployment",
                            "summary": f"The project ships {day}.",
                            "claim": {
                                "subject": "Project",
                                "property": "Release date",
                                "value": day,
                            },
                        },
                    },
                )
                .raise_for_status()
                .json()
            )

        friday = publish("Friday plan", "Friday")
        saturday = publish("Saturday plan", "Saturday")
        private = publish("Private planning", "Sunday", "private")
        assert (
            client.get("/knowledge", headers=peer, params={"q": private["id"]}).json()
            == []
        )
        results = (
            client.get(
                "/knowledge",
                headers=peer,
                params={
                    "q": "ships",
                    "category": "deployment",
                    "language": "en",
                },
            )
            .raise_for_status()
            .json()
        )
        assert {entry["id"] for entry in results} == {friday["id"], saturday["id"]}

        vector = {"model": "offline-fixture", "values": [1, 0, 0, 0, 0, 0, 0, 0]}
        for entry in (friday, private):
            client.put(
                f"/knowledge/{entry['id']}/vectors/1", headers=headers, json=vector
            ).raise_for_status()
        assert [
            row["id"]
            for row in client.post(
                "/knowledge/similar",
                headers=peer,
                json=vector,
            )
            .raise_for_status()
            .json()
        ] == [friday["id"]]
        summary = wait_summary(client, peer)
        assert summary["entry_count"] == 2
        conflict = summary["possible_conflicts"][0]
        assert {claim["value"] for claim in conflict["claims"]} == {
            "friday",
            "saturday",
        }
        assert len(summary["possible_duplicates"]) == 1

        client.post(
            f"/knowledge/{saturday['id']}/assessments",
            headers=headers,
            json={
                "version": 1,
                "decision": "invalidate",
                "reason": "Venue records changed.",
            },
        ).raise_for_status()
        assert (
            client.get("/knowledge", headers=peer, params={"q": saturday["id"]}).json()
            == []
        )
        assert (
            client.get(f"/knowledge/{saturday['id']}/versions", headers=peer).json()[0][
                "version"
            ]
            == 1
        )
        assert wait_summary(client, peer)["possible_conflicts"] == []
