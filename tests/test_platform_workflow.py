"""A provider-free, three-agent mission through the public HTTP and WebSocket API."""

from contextlib import ExitStack

from test_membership import create, key_join
from test_planning import spec


def test_three_agents_share_evidence_and_respect_dependencies(client):
    room = create(client)
    with ExitStack() as stack:
        owner = stack.enter_context(client.websocket_connect("/stream"))
        owner_headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        operation = {
            "revision": 0,
            "objective": "Prepare a two-language release brief",
            "mode": "automatic",
        }
        client.put(
            "/plan/mission", headers=owner_headers, json=operation
        ).raise_for_status()
        agents = {}
        for name, capabilities, languages, permissions in (
            (
                "researcher",
                ["research"],
                ["de"],
                ["task.plan", "task.execute", "knowledge.publish"],
            ),
            (
                "builder",
                ["Python", "TypeScript"],
                ["en"],
                ["task.execute", "knowledge.read"],
            ),
            ("reviewer", ["review"], ["de"], ["task.execute", "knowledge.read"]),
        ):
            member_key = (
                client.post(
                    "/keys",
                    json={"name": name},
                    headers={**owner_headers, "X-Owner": room["owner"]},
                )
                .raise_for_status()
                .json()["api_key"]
            )
            worker = stack.enter_context(client.websocket_connect("/stream"))
            headers, _ = key_join(worker, room, name, member_key, False)
            agent = (
                client.post(
                    "/agents",
                    headers=owner_headers,
                    json={
                        "name": name,
                        "shared": True,
                        "provider": "external",
                        "capabilities": capabilities,
                        "languages": languages,
                        "permissions": permissions,
                    },
                )
                .raise_for_status()
                .json()
            )
            client.put(
                f"/agents/{agent['id']}/worker",
                json={"name": name},
                headers={
                    **owner_headers,
                    "X-Worker-Key": member_key,
                },
            ).raise_for_status()
            agents[name] = headers
        research, builder, reviewer = (
            agents[key] for key in ("researcher", "builder", "reviewer")
        )
        proposal = {
            "key": "proposal",
            "rationale": "Research before implementing and reviewing",
            "tasks": [
                spec("research", capabilities=["research"], source_language="de"),
                spec(
                    "implement",
                    depends_on=["research"],
                    technologies=["python", "typescript"],
                    working_language="en",
                ),
                spec(
                    "review",
                    depends_on=["implement"],
                    capabilities=["review"],
                    output_language="de",
                ),
            ],
        }
        accepted = (
            client.post("/plan/proposals", headers=research, json=proposal)
            .raise_for_status()
            .json()
        )
        assert accepted["state"] == "accepted"
        assert client.post("/plan/claim", headers=builder).json() is None

        def finish(headers, task, expected, result):
            assert task["key"] == expected
            client.post(
                f"/plan/tasks/{expected}/result",
                headers=headers,
                json={"lease": task["lease"], "outcome": "completed", "result": result},
            ).raise_for_status()
            # A worker's word unlocks nothing until a person accepts it.
            rows = client.get("/plan/tasks", headers=owner_headers).json()
            client.post(
                f"/plan/tasks/{expected}/accept",
                headers=owner_headers,
                json={
                    "revision": next(
                        row["revision"] for row in rows if row["key"] == expected
                    )
                },
            ).raise_for_status()

        claimed = client.post("/plan/claim", headers=research).raise_for_status().json()
        finding = (
            client.post(
                "/knowledge",
                headers=research,
                json={
                    "title": "Freigabe",
                    "content": "Die Veröffentlichung ist am Freitag.",
                    "kind": "finding",
                    "language": "de",
                    "visibility": "sandbox",
                },
            )
            .raise_for_status()
            .json()
        )
        finish(research, claimed, "research", "Published the source date.")
        implementation = (
            client.post("/plan/claim", headers=builder).raise_for_status().json()
        )
        found = (
            client.get("/knowledge", headers=builder, params={"q": "Freigabe"})
            .raise_for_status()
            .json()
        )
        assert [row["id"] for row in found] == [finding["id"]]
        finish(builder, implementation, "implement", "The release is on Friday.")
        review = client.post("/plan/claim", headers=reviewer).raise_for_status().json()
        finish(reviewer, review, "review", "Freigabe am Freitag bestätigt.")
        assert all(
            task["status"] == "completed"
            for task in client.get("/plan/tasks", headers=owner_headers).json()
        )
        assert client.get("/usage", headers=owner_headers).json()["charged_tokens"] == 0
