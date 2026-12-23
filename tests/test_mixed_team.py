"""One mission shared by native, Claude Code and Codex agents."""

import io
import time
import zipfile

import pytest
from gateway_worker import Worker, archive, connect, credential
from office_team import (
    WORK,
    agent,
    control,
    events,
    mission,
    owner,
    script,
    start,
    submit,
    task,
)
from test_membership import create

import server
from bridges.runtimes import report_schema

TEAM = [*WORK, "task.delegate", "task.review"]


class Team:
    def __init__(self, client, headers):
        self.client, self.headers = client, headers
        self.claude, self.claude_worker = self.join("Claude", "claude-code")
        self.codex, self.codex_worker = self.join("Codex", "codex")
        self.native = agent(client, headers, "Tester", TEAM)

    def join(self, name, runtime):
        aid, worker = connect(self.client, self.headers, name, TEAM)
        worker.runtime = runtime
        worker.register().raise_for_status()
        return aid, worker

    def get(self, path):
        return self.client.get(path, headers=self.headers).raise_for_status().json()

    def assign(self, *tasks, agents=None, **values):
        return self.client.post(
            "/runtime/team",
            headers=self.headers,
            json={
                "key": "team",
                "tasks": list(tasks),
                "agents": agents or [self.claude, self.codex, self.native],
                "allow_provider": True,
                **values,
            },
        )

    def run(self, rid):
        return self.get(f"/runtime/runs/{rid}")

    def latest(self, key):
        return next(run for run in self.get("/runtime/runs") if run["task"] == key)

    def until(self, test):
        for _ in range(100):
            if test():
                return
            time.sleep(0.1)
        pytest.fail("The team did not reach the expected state.")

    def accept(self, rid):
        control(self.client, self.headers, rid, "accept").raise_for_status()


@pytest.fixture
def team(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        yield Team(client, headers)


def test_one_mission_orders_three_runtimes(team, monkeypatch):
    client, headers = team.client, team.headers
    seen = script(monkeypatch, {"Tester": [submit("Notes written")]})
    task(client, headers, "research", team.claude)
    task(client, headers, "notes", team.native)
    task(client, headers, "build", team.codex, depends_on=["research"])
    runs = {
        run["task"]: run["id"]
        for run in team.assign("research", "notes", "build").raise_for_status().json()
    }
    # Independent work runs at the same time. Dependent work waits for acceptance.
    job = team.claude_worker.claim()
    assert job["task"] == "research" and team.codex_worker.claim() is None
    team.until(lambda: team.run(runs["notes"])["state"] == "verifying")
    assert seen["Tester"] and team.run(runs["research"])["state"] == "running"
    team.claude_worker.upload(job, "plan.md", b"Use a queue").raise_for_status()
    team.claude_worker.finish(job, summary="Researched").raise_for_status()
    assert team.codex_worker.claim() is None
    team.accept(runs["research"])
    job = team.codex_worker.claim()
    assert (job["task"], job["inputs"]) == ("build", ["research"])
    assert job["context"]["dependency_results"][0]["result"] == "Researched"
    data = team.codex_worker.on(job, "inputs", "GET").raise_for_status().content
    with zipfile.ZipFile(io.BytesIO(data)) as inputs:
        assert inputs.read("research/files/plan.md") == b"Use a queue"
    view = team.get("/runtime/progress")
    assert (view["percent"], view["tasks"]["completed"]) == (33, 1)
    states = {item["name"]: item for item in view["agents"]}
    assert [states[name]["runtime"] for name in ("Claude", "Codex", "Tester")] == [
        "claude-code",
        "codex",
        "native",
    ]
    assert states["Codex"]["runs"][0]["task"] == "build"


def test_assignment_uses_capability_runtime_and_workload(team):
    client, headers = team.client, team.headers
    other, worker = connect(client, headers, "Pythonist", TEAM, capabilities=["python"])
    worker.runtime = "codex"
    worker.register().raise_for_status()
    offline, _ = connect(client, headers, "Offline", TEAM, capabilities=["python"])
    task(client, headers, "code", technologies=["python"])
    task(client, headers, "any", runtimes=["codex"])
    names = [item["agent"] for item in team.get("/runtime/tasks/code/candidates")]
    assert names == [other, offline]
    codex = [item["runtime"] for item in team.get("/runtime/tasks/any/candidates")]
    assert codex == ["codex", "codex"]
    client.put(
        f"/gateway/agents/{other}/pause", headers=headers, json={"paused": True}
    ).raise_for_status()
    names = [item["agent"] for item in team.get("/runtime/tasks/code/candidates")]
    assert names == [offline]
    for key in ("one", "two"):
        task(client, headers, key)
    team.assign("one", "two", agents=[team.claude, team.codex]).raise_for_status()
    assert {team.latest(key)["agent"] for key in ("one", "two")} == {
        team.claude,
        team.codex,
    }


def test_failed_worker_is_replaced_inside_its_team(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.claude)
    task(client, headers, "other", team.codex)
    project = client.post(
        "/projects?name=App", headers=headers, content=archive(app_py="print(1)\n")
    ).json()["id"]
    wid = client.post(
        f"/projects/{project}/workspaces",
        headers=headers,
        json={"task": "build", "agent": team.claude, "profile": "python"},
    ).json()["id"]
    team.assign("build", agents=[team.claude, team.codex]).raise_for_status()
    other = start(client, headers, "other", allow_provider=True)
    working = team.codex_worker.claim()
    job = team.claude_worker.claim()
    team.claude_worker.on(
        job,
        "stop",
        json={"key": "stop-key-1", "reason": "Usage limit reached", "retry": False},
    ).raise_for_status()
    team.until(lambda: team.latest("build")["agent"] == team.codex)
    assert team.run(job["run"])["state"] == "failed"
    # The other agent's work is unaffected, and it takes the moved task afterwards.
    assert team.run(other)["state"] == "running"
    team.codex_worker.finish(working).raise_for_status()
    moved = team.codex_worker.claim()
    assert (moved["task"], moved["workspace"]["id"]) == ("build", wid)
    # Every agent has now been tried, so the work stops instead of moving in circles.
    team.codex_worker.on(
        moved, "stop", json={"key": "stop-key-2", "reason": "Broken", "retry": False}
    ).raise_for_status()
    team.until(lambda: events(client, headers, "task.reassignment_unavailable"))
    assert team.latest("build")["state"] == "failed"
    assert len(events(client, headers, "task.reassigned")) == 1


def test_disconnected_worker_loses_waiting_work_but_refused_work_stays(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.claude)
    task(client, headers, "hard", team.codex)
    team.assign("build", "hard", agents=[team.claude, team.codex]).raise_for_status()
    job = team.codex_worker.claim()
    team.codex_worker.finish(job, "blocked", "Impossible").raise_for_status()
    with server.store.connect() as db:
        db.execute(
            "update gateway_workers set heartbeat=now()-interval '5 minutes' where agent=%s",
            (team.claude,),
        )
        db.execute("update agent_runs set created=now()-interval '5 minutes'")
    team.until(lambda: team.latest("build")["agent"] == team.codex)
    assert team.latest("hard")["agent"] == team.codex
    assert team.latest("hard")["state"] == "failed"


def test_coordinator_moves_work_between_runtimes(team, monkeypatch):
    client, headers = team.client, team.headers
    script(monkeypatch, {"Tester": [submit("Done by the native agent")]})
    task(client, headers, "build", team.claude)
    rid = start(client, headers, "build", allow_provider=True)
    job = team.claude_worker.claim()

    def move(target, version):
        return client.post(
            f"/runtime/runs/{rid}/reassign",
            headers=headers,
            json={"agent": target, "version": version},
        )

    version = team.run(rid)["version"]
    assert move(team.claude, version).status_code == 422
    assert team.run(rid)["state"] == "running"
    assert move(team.native, version + 5).status_code == 409
    moved = move(team.native, version).raise_for_status().json()["id"]
    assert team.claude_worker.finish(job).status_code == 409
    team.until(lambda: team.run(moved)["state"] == "verifying")


def test_external_agents_delegate_and_review_across_runtimes(team, monkeypatch):
    client, headers = team.client, team.headers
    client.put(
        "/plan/mission",
        headers=headers,
        json={"revision": 1, "objective": "Prepare the notes", "mode": "automatic"},
    ).raise_for_status()
    review = {
        "action": "review",
        "verdict": "supports",
        "confidence": "high",
        "findings": "Checked",
    }
    script(monkeypatch, {"Tester": [review]})
    task(client, headers, "build", team.claude)
    rid = start(client, headers, "build", allow_provider=True)
    job = team.claude_worker.claim()
    subtask = {
        "key": "part",
        "title": "One part",
        "instructions": "Do it",
        "criteria": "Done",
        "depends_on": [],
        "assignee": team.codex,
    }
    done = team.claude_worker.finish(
        job, "delegate", "Codex is faster", delegation={"tasks": [subtask]}
    )
    assert done.raise_for_status().json() == {"state": "ready"}
    assert team.claude_worker.claim() is None
    part = team.codex_worker.claim()
    assert part["task"] == "part"
    team.codex_worker.finish(part, summary="Part done").raise_for_status()
    team.accept(part["run"])
    job = team.claude_worker.claim()
    assert job["run"] == rid
    assert job["context"]["dependency_results"][0]["result"] == "Part done"
    team.claude_worker.finish(
        job, reviewers=[team.native, "nobody"], summary="All done"
    ).raise_for_status()
    team.until(lambda: any(item["verdict"] for item in team.get("/runtime/reviews")))
    team.until(lambda: team.run(rid)["state"] == "verifying")
    kinds = [item["kind"] for item in team.run(rid)["checkpoint"]["journal"]]
    assert kinds[-2:] == ["review_requested", "request_review_rejected"]
    # An external agent can also be the reviewer, and must give a verdict.
    client.post(
        "/runtime/reviews", headers=headers, json={"run": rid, "reviewer": team.codex}
    ).raise_for_status()
    check = team.codex_worker.claim()
    assert check["review"] and check["policy"]["access"] == "read"
    assert "verdict" in report_schema(check)["properties"]
    assert team.codex_worker.finish(check).status_code == 422
    verdict = {
        "verdict": "disputes",
        "confidence": "low",
        "disagreements": ["No tests"],
    }
    team.codex_worker.finish(
        check, verdict=verdict, summary="Untested"
    ).raise_for_status()
    assert control(client, headers, rid, "accept").status_code == 409


def test_dependent_agent_may_read_but_not_change_code(team, monkeypatch):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.codex)
    task(client, headers, "check", team.native, depends_on=["build"])
    project = client.post(
        "/projects?name=App", headers=headers, content=archive(app_py="print(1)\n")
    ).json()["id"]
    wid = client.post(
        f"/projects/{project}/workspaces",
        headers=headers,
        json={"task": "build", "agent": team.codex, "profile": "python"},
    ).json()["id"]
    tools = {}
    for item in team.get("/tools/registry")["tools"]:
        if item["id"].endswith(("code.read", "code.write", "code.list")):
            tools[item["id"].split("/")[-1]] = item["id"]
            client.put(
                f"/tools/registry/{item['id']}/grants",
                headers=headers,
                json={"agent": team.native, "version": item["version"]},
            ).raise_for_status()
    call = {"action": "call_tool", "tool": tools["code.read"]}
    write = {"action": "call_tool", "tool": tools["code.write"]}
    changed = {"workspace": wid, "revision": 0, "path": "app.py", "text": "x"}
    seen = script(
        monkeypatch,
        {
            "Tester": [
                {**call, "arguments": {"workspace": wid, "path": "app.py"}},
                {**write, "arguments": changed},
                submit("Checked"),
            ]
        },
    )
    rid = start(client, headers, "build", allow_provider=True)
    check = start(
        client,
        headers,
        "check",
        connected_tools=[tools["code.read"], tools["code.write"]],
    )
    team.codex_worker.finish(team.codex_worker.claim()).raise_for_status()
    team.accept(rid)
    team.until(lambda: team.run(check)["state"] in ("waiting_for_tool", "verifying"))

    def settled():
        run = team.run(check)
        if run["state"] == "waiting_for_tool" and run["checkpoint"].get("tool_review"):
            control(client, headers, check, "approve_tool")
        return run["state"] == "verifying"

    team.until(settled)
    text = str(seen["Tester"][-1])
    assert "print(1)" in text and "Workspace unavailable" in text
    detail = team.get(f"/projects/workspaces/{wid}")
    assert detail["head"] == 0


def test_replacement_credential_keeps_the_agent_identity(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.claude)
    rid = start(client, headers, "build", allow_provider=True)
    team.claude_worker.finish(team.claude_worker.claim()).raise_for_status()
    # The same agent continues on another runtime, with its history.
    token = credential(client, headers, team.claude)["token"]
    Worker(client, token, "codex").register().raise_for_status()
    row = next(
        item
        for item in team.get("/runtime/capabilities")
        if item["agent"] == team.claude
    )
    assert (row["runtime"], row["name"], row["slots"]) == ("codex", "Claude", 2)
    assert team.run(rid)["agent"] == team.claude
