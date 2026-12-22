from concurrent.futures import ThreadPoolExecutor

from test_membership import apply, create, key_join


def spec(key, **overrides):
    return {
        "key": key,
        "title": key,
        "instructions": "Do work",
        "criteria": "Return a result",
        **overrides,
    }


def test_dependency_order_concurrency_and_mission_revisions(client):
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
        mission = {"revision": 0, "objective": "Prepare reports"}
        client.put(
            "/plan/mission", headers=owner_headers, json=mission
        ).raise_for_status()
        for item in (
            spec("research"),
            spec("report", depends_on=["research"]),
            spec("assets"),
        ):
            client.put(
                "/plan/tasks", headers=owner_headers, json=item
            ).raise_for_status()
        cycle = spec("research", revision=1, depends_on=["report"])
        assert (
            client.put("/plan/tasks", headers=owner_headers, json=cycle).status_code
            == 422
        )
        assert (
            client.post("/plan/claim?key=report", headers=owner_headers).json() is None
        )

        def claim(headers):
            return (
                client.post("/plan/claim?key=research", headers=headers)
                .raise_for_status()
                .json()
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(claim, (owner_headers, member_headers)))
        assert sum(outcome is not None for outcome in outcomes) == 1
        winning, other = (
            (owner_headers, member_headers)
            if outcomes[0]
            else (member_headers, owner_headers)
        )
        research = outcomes[0] or outcomes[1]
        assets = (
            client.post("/plan/claim?key=assets", headers=other)
            .raise_for_status()
            .json()
        )
        assert assets["status"] == "running"

        def finish(task, headers):
            return client.post(
                f"/plan/tasks/{task['key']}/result",
                headers=headers,
                json={
                    "lease": task["lease"],
                    "outcome": "completed",
                    "result": "Result",
                },
            )

        finish(research, winning).raise_for_status()
        finish(assets, other).raise_for_status()
        report = (
            client.post("/plan/claim?key=report", headers=winning)
            .raise_for_status()
            .json()
        )
        update = {
            "revision": 1,
            "objective": "Update reports",
            "affected": ["research"],
        }
        changed = (
            client.put("/plan/mission", headers=owner_headers, json=update)
            .raise_for_status()
            .json()
        )
        assert changed["affected"] == ["report", "research"]
        assert finish(report, winning).status_code == 409
        rows = client.get("/plan/tasks", headers=owner_headers).json()
        assert {task["key"]: task["status"] for task in rows} == {
            "research": "waiting",
            "report": "waiting",
            "assets": "completed",
        }
        events = client.get("/plan/events", headers=member_headers).json()
        assert [event["kind"] for event in events[-3:]] == [
            "task.invalidated",
            "task.invalidated",
            "mission.revised",
        ]


def test_mission_socket_resumes_its_own_cursor(client):
    room = create(client)
    with client.websocket_connect("/stream") as owner:
        headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=headers,
            json={
                "revision": 0,
                "objective": "Verify separate cursors",
            },
        ).raise_for_status()
        first = client.get("/plan/events", headers=headers).json()[0]["cursor"]
        client.put("/plan/tasks", headers=headers, json=spec("one")).raise_for_status()
        with client.websocket_connect("/stream") as listening:
            listening.send_json(
                {
                    "sandbox_id": room["sandbox_id"],
                    "api_key": room["api_key"],
                    "name": "Owner",
                    "human": True,
                    "capabilities": ["mission-events"],
                    "work_cursor": first,
                }
            )
            assert listening.receive_json()["type"] == "joined"
            frame = listening.receive_json()
            assert frame["type"] == "mission-events"
            assert [event["kind"] for event in frame["events"]] == ["task.created"]
            assert frame["events"][0]["cursor"] > first
