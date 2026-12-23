"""Measured activity for native and external agents in one report."""

from office_team import mission, owner, script, submit, task
from test_membership import create
from test_mixed_team import Team


def test_report_measures_every_runtime(client, monkeypatch):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        empty = client.get("/analytics", headers=headers).json()
        assert empty["timeline"] == empty["durations"] == empty["outcomes"] == []
        assert len(empty["usage"]) == 8 and not any(p["cost"] for p in empty["usage"])
        team = Team(client, headers)
        script(monkeypatch, {"Tester": [submit("Checked")]})
        task(client, headers, "build", team.claude)
        task(client, headers, "test", team.native)
        team.assign("build", "test").raise_for_status()
        job = team.claude_worker.claim()
        report = client.get("/analytics?days=1", headers=headers).json()
        load = {item["agent"]: item for item in report["workload"]}
        assert load[team.claude]["running"] == 1 and load[team.codex]["running"] == 0
        usage = {"model": "m", "input_tokens": 90, "output_tokens": 10, "cost_usd": 0.5}
        team.claude_worker.finish(
            job, extra={"usage": usage, "duration_ms": 2000}
        ).raise_for_status()
        team.accept(job["run"])
        team.until(lambda: team.latest("test")["state"] == "verifying")
        report = client.get("/analytics?days=30", headers=headers).json()
        assert report["progress"]["completed"] == 1
        assert sum(period["claude-code"] for period in report["usage"]) == 100
        assert sum(period["cost"] or 0 for period in report["usage"]) == 0.5
        assert [(item["name"], item["completed"]) for item in report["outcomes"]] == [
            ("Claude", 1)
        ]
        assert {item["task"] for item in report["durations"]} == {"build", "test"}
        assert {item["name"] for item in report["timeline"]} == {"Claude", "Tester"}
        assert all(item["ended"] >= item["started"] for item in report["timeline"])
        assert client.get("/analytics?days=5", headers=headers).status_code == 422
        # Workers cannot read the report, and another sandbox sees none of it.
        assert client.get(
            "/analytics",
            headers={"Authorization": f"Bearer {team.claude_worker.token}"},
        ).status_code in (401, 403)
        other = create(client)
        with client.websocket_connect("/stream") as second:
            outside = owner(second, other)
            mission(client, outside)
            assert client.get("/analytics", headers=outside).json()["timeline"] == []


def test_tool_choice_shows_before_the_first_connection(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        body = {
            "name": "Coder",
            "provider": "external",
            "tool": "codex",
            "shared": True,
        }
        agent = client.post("/agents", headers=headers, json=body).json()
        assert agent["runtime"] == "codex" and agent["status"] == "offline"


def test_watching_live_pages_does_not_use_the_change_limit(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        for _ in range(12):
            for path in ("/analytics", "/gateway", "/operations/state", "/usage"):
                assert client.get(path, headers=headers).status_code == 200
        task(client, headers, "build", None)
