"""A scripted model contract driving planner, two simultaneous tasks and review."""

import json
import time
from threading import Barrier

from test_agent_runtime import wait_state
from test_membership import create, key_join
from test_planning import spec

from agents import model_adapters


def plan_result(client, auth, key):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        outcome = (
            client.get(f"/runtime/plans/{key}", headers=auth).raise_for_status().json()
        )
        if outcome["generation"]["state"] not in ("queued", "running"):
            return outcome
        time.sleep(0.06)
    raise AssertionError("The plan did not finish.")


def test_model_planner_and_parallel_team(client, monkeypatch):
    room = create(client)
    parallel = Barrier(2, timeout=6)
    plan = [
        spec("collect", title="Collect a sample", capabilities=["research"]),
        spec("check", title="Check a sample", capabilities=["verify"]),
        spec(
            "report",
            title="Write the report",
            capabilities=["research"],
            depends_on=["collect", "check"],
        ),
    ]

    def model(provider, name, key, system, messages, limit):
        context = json.loads(messages[-1]["content"])
        if "team" in context:
            assert len(context["team"]) == 2
            reply = {
                "rationale": "Collect and check samples independently.",
                "tasks": plan,
            }
        else:
            title = context["task"]
            if title != "Write the report":
                parallel.wait()
            else:
                assert len(context["dependency_results"]) == 2
            reply = {"action": "submit", "summary": title + " complete"}
        return model_adapters.Completion(json.dumps(reply), 0, 0)

    monkeypatch.setattr(model_adapters, "complete", model)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Prepare a report from synthetic measurements",
                "mode": "hybrid",
            },
        ).raise_for_status()
        agents = {}
        for role, permissions, capabilities in (
            ("planner", ["task.plan"], []),
            ("researcher", ["task.execute"], ["research"]),
            ("reviewer", ["task.execute"], ["verify"]),
        ):
            agents[role] = (
                client.post(
                    "/agents",
                    headers=auth,
                    json={
                        "name": role,
                        "shared": True,
                        "permissions": permissions,
                        "capabilities": capabilities,
                    },
                )
                .raise_for_status()
                .json()["id"]
            )
        request = {"key": "decompose", "planner": agents["planner"]}
        queued = (
            client.post("/runtime/plans", headers=auth, json=request)
            .raise_for_status()
            .json()
        )
        drafted = plan_result(client, auth, "decompose")
        assert drafted["generation"]["state"] == "completed"
        assert drafted["id"] == queued["id"]
        assert client.get("/plan/tasks", headers=auth).json() == []
        client.post(
            f"/plan/proposals/{drafted['proposal']}",
            headers=auth,
            json={
                "action": "accept",
            },
        ).raise_for_status()
        team_request = {
            "key": "work",
            "tasks": ["collect", "check", "report"],
            "agents": [agents["researcher"], agents["reviewer"]],
        }
        queued_runs = (
            client.post("/runtime/team", headers=auth, json=team_request)
            .raise_for_status()
            .json()
        )
        lookup = {run["task"]: run["id"] for run in queued_runs}
        assert queued_runs[0]["agent"] == agents["researcher"]
        assert queued_runs[1]["agent"] == agents["reviewer"]
        assert [
            run["id"]
            for run in client.post(
                "/runtime/team",
                headers=auth,
                json=team_request,
            )
            .raise_for_status()
            .json()
        ] == [run["id"] for run in queued_runs]
        for task in ("collect", "check", "report"):
            rid = lookup[task]
            run = wait_state(client, auth, rid, "verifying")
            client.post(
                f"/runtime/runs/{rid}/control",
                headers=auth,
                json={
                    "action": "accept",
                    "version": run["version"],
                },
            ).raise_for_status()
        assert {
            task["status"] for task in client.get("/plan/tasks", headers=auth).json()
        } == {"completed"}


def test_model_planning_rejects_cycles_before_publication(client, monkeypatch):
    room = create(client)

    def model(*args):
        return model_adapters.Completion(
            json.dumps(
                {
                    "rationale": "invalid graph",
                    "tasks": [
                        spec("left", depends_on=["right"]),
                        spec("right", depends_on=["left"]),
                    ],
                }
            ),
            0,
            0,
        )

    monkeypatch.setattr(model_adapters, "complete", model)
    with client.websocket_connect("/stream") as ws:
        auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=auth,
            json={
                "revision": 0,
                "objective": "Exercise graph validation",
                "mode": "automatic",
            },
        ).raise_for_status()
        planner = (
            client.post(
                "/agents",
                headers=auth,
                json={
                    "name": "Planner",
                    "shared": True,
                    "permissions": ["task.plan"],
                },
            )
            .raise_for_status()
            .json()
        )
        client.post(
            "/runtime/plans",
            headers=auth,
            json={
                "key": "cyclic",
                "planner": planner["id"],
                "auto_accept": True,
            },
        ).raise_for_status()
        outcome = plan_result(client, auth, "cyclic")
        assert outcome["generation"]["state"] == "failed"
        assert outcome["proposal"] is None
        assert client.get("/plan/proposals", headers=auth).json() == []
        assert client.get("/plan/tasks", headers=auth).json() == []
