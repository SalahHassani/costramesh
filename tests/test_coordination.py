from test_membership import create, key_join
from test_planning import spec


def test_proposals_roles_and_clarification(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as worker,
    ):
        headers, _ = key_join(owner, room, "Owner", room["api_key"], True)
        worker_key = (
            client.post(
                "/keys",
                json={"name": "Worker"},
                headers={**headers, "X-Owner": room["owner"]},
            )
            .raise_for_status()
            .json()["api_key"]
        )
        worker_auth, _ = key_join(worker, room, "Worker", worker_key, False)
        agent = (
            client.post(
                "/agents",
                headers=headers,
                json={
                    "name": "Planner",
                    "provider": "external",
                    "shared": True,
                    "permissions": ["task.plan", "task.execute"],
                },
            )
            .raise_for_status()
            .json()
        )
        client.put(
            f"/agents/{agent['id']}/worker",
            headers={**headers, "X-Worker-Key": worker_key},
            json={"name": "Worker"},
        ).raise_for_status()
        objective = {"revision": 0, "objective": "Prepare a report", "mode": "hybrid"}
        client.put("/plan/mission", headers=headers, json=objective).raise_for_status()
        role_path = f"/plan/roles/{agent['id']}"
        client.put(
            role_path, headers=headers, json={"role": "Researcher"}
        ).raise_for_status()
        assert (
            client.put(
                role_path, headers=worker_auth, json={"role": "Reviewer", "revision": 1}
            ).status_code
            == 403
        )
        assert (
            client.get("/plan/roles", headers=worker_auth).json()[0]["role"]
            == "Researcher"
        )
        proposal = {
            "key": "proposal",
            "rationale": "Gather sources first",
            "tasks": [
                spec("report", depends_on=["sources"]),
                spec("sources", assignee=agent["id"]),
            ],
        }
        pending = (
            client.post("/plan/proposals", headers=worker_auth, json=proposal)
            .raise_for_status()
            .json()
        )
        assert pending["state"] == "pending"
        assert (
            client.post("/plan/proposals", headers=worker_auth, json=proposal).json()
            == pending
        )
        path = f"/plan/proposals/{pending['id']}"
        client.post(path, headers=headers, json={"action": "accept"}).raise_for_status()
        assert client.get("/plan/tasks", headers=headers).json()[1]["key"] == "sources"
        lease = (
            client.post("/plan/claim?key=sources", headers=worker_auth)
            .raise_for_status()
            .json()
        )
        question = (
            client.post(
                "/plan/tasks/sources/question",
                headers=worker_auth,
                json={
                    "lease": lease["lease"],
                    "question": "Which date should the report use?",
                },
            )
            .raise_for_status()
            .json()
        )
        assert question["status"] == "blocked"
        assert (
            client.post("/plan/claim?key=sources", headers=worker_auth).json() is None
        )
        client.post(
            f"/plan/questions/{question['id']}",
            headers=headers,
            json={"answer": "Use Friday."},
        ).raise_for_status()
        assert (
            client.post("/plan/claim?key=sources", headers=worker_auth).json()["status"]
            == "running"
        )
        assert (
            client.get("/plan/questions", headers=worker_auth).json()[0]["answer"]
            == "Use Friday."
        )
        client.put(
            "/plan/mission",
            headers=headers,
            json={**objective, "revision": 1, "mode": "automatic"},
        ).raise_for_status()
        automatic = {
            "key": "auto",
            "rationale": "A separate task",
            "tasks": [spec("appendix")],
        }
        assert (
            client.post("/plan/proposals", headers=worker_auth, json=automatic).json()[
                "state"
            ]
            == "accepted"
        )
