"""Hostile and broken external workers: credentials, leases, limits, recovery and isolation."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from gateway_worker import Worker, archive, connect, credential
from office_team import WORK, agent, control, mission, owner, recovered, start, task
from test_gateway import expire, run_of, wait
from test_membership import create, key_join
from test_mixed_team import Team

import recovery
import server
from core.local_db import local


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder")
        worker.register().raise_for_status()
        yield client, headers, aid, worker


def queue(desk, key="build", **values):
    client, headers, aid, _ = desk
    task(client, headers, key, aid)
    return start(client, headers, key, allow_provider=True, **values)


def change(client, headers, aid, **values):
    """Edit the owner's profile of an agent."""
    row = next(
        a for a in client.get("/agents", headers=headers).json() if a["id"] == aid
    )
    fields = (
        "name",
        "description",
        "provider",
        "instructions",
        "permissions",
        "shared",
    )
    body = {**{key: row[key] for key in fields}, "revision": row["revision"], **values}
    client.put(f"/agents/{aid}", headers=headers, json=body).raise_for_status()


def test_expired_credential_ends_access_and_the_work_continues(desk):
    client, headers, aid, worker = desk
    rid = queue(desk)
    job = worker.claim()
    with server.store.connect() as db:
        db.execute("update gateway_credentials set expires=clock_timestamp()")
    for reply in (worker.beat(job), worker.finish(job), worker.register()):
        assert reply.status_code == 401
    listed = client.get("/gateway", headers=headers).json()[0]
    assert not listed["credentials"][0]["active"] and not listed["workers"][0]["online"]
    expire(rid)
    wait(client, headers, rid, "ready")
    renewed = Worker(client, credential(client, headers, aid)["token"])
    renewed.register().raise_for_status()
    again = renewed.claim()
    assert (again["run"], again["attempt"]) == (rid, 2)


def test_concurrent_claims_and_reports_happen_once(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    workers = [Worker(client, worker.token) for _ in range(6)]
    for item in workers:
        item.register().raise_for_status()
    with ThreadPoolExecutor(6) as pool:
        claims = list(pool.map(lambda item: item.claim(), workers))
        jobs = [job for job in claims if job]
        assert [job["run"] for job in jobs] == [rid]
        same = list(
            pool.map(lambda _: worker.finish(jobs[0], key="same-key"), range(5))
        )
    assert {reply.status_code for reply in same} == {200}
    run = run_of(client, headers, rid)
    assert (run["state"], len(run["steps"])) == ("verifying", 1)
    # The same key cannot name a different report.
    changed = worker.finish(jobs[0], key="same-key", summary="Other")
    assert changed.status_code == 409


def test_an_old_lease_opens_nothing(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    old = worker.claim()
    expire(rid)
    wait(client, headers, rid, "ready")
    new = Worker(client, worker.token)
    new.register().raise_for_status()
    job = new.claim()
    assert job["run"] == rid and job["lease"] != old["lease"]
    stop = {"key": uuid4().hex, "reason": "Late"}
    for reply in (
        worker.on(old, "progress", json={"note": "Late"}),
        worker.upload(old, "late.txt", b"late"),
        worker.on(old, "workspace", "GET"),
        worker.on(old, "inputs", "GET"),
        worker.on(old, "stop", json=stop),
        worker.finish(old),
    ):
        assert reply.status_code == 409
    assert not worker.beat(old).json()["runs"][0]["continue"]
    new.finish(job).raise_for_status()
    assert "artifacts" not in run_of(client, headers, rid)["checkpoint"]["submission"]


def test_sandboxes_share_no_agents_messages_or_files(desk):
    client, headers, aid, worker = desk
    rid = queue(desk)
    job = worker.claim()
    file = worker.upload(job, "private.txt", b"private").json()
    other = create(client, "Other")
    with client.websocket_connect("/stream") as ws:
        foreign, _ = key_join(ws, other, "Other", other["api_key"], True)
        mission(client, foreign, mode="hybrid")
        inside, stranger = connect(client, foreign, "Spy", [*WORK, "task.delegate"])
        stranger.register().raise_for_status()
        task(client, foreign, "spy", inside)
        start(client, foreign, "spy", allow_provider=True, max_steps=4)
        mine = stranger.claim()
        note = {"kind": "message", "audience": "selected", "to": [aid], "text": "Hi"}
        stranger.finish(
            mine, "ask", "Asking", ask={"to": aid, "question": "Hi"}, messages=[note]
        ).raise_for_status()
        mine = stranger.claim()
        kinds = [item["kind"] for item in mine["context"]["recent_checkpoints"]]
        assert kinds[-2:] == ["message_rejected", "ask_agent_rejected"]
        for path in ("progress", "stop"):
            body = {} if path == "progress" else {"key": uuid4().hex, "reason": "x"}
            assert stranger.on(job, path, json=body).status_code == 404
        assert stranger.on(job, "inputs", "GET").status_code == 404
        assert client.get(f"/runtime/runs/{rid}", headers=foreign).status_code == 404
        path = f"/files/{file['file']}/1"
        assert client.get(path, headers=foreign).status_code == 404
        move = {"agent": aid, "version": 1}
        reply = client.post(
            f"/runtime/runs/{mine['run']}/reassign", headers=foreign, json=move
        )
        assert reply.status_code in (404, 409, 422)
        assert client.get("/runtime/messages", headers=foreign).json() == []
        assert "Builder" not in client.get("/runtime/progress", headers=foreign).text
    assert client.get("/runtime/messages", headers=headers).json() == []


def test_a_report_cannot_use_permissions_the_agent_lacks(desk):
    client, headers, aid, worker = desk
    change(client, headers, aid, permissions=["task.execute"])
    rid = queue(desk, max_steps=6)
    peer = agent(client, headers, "Peer")
    subtask = {
        "key": "extra",
        "title": "Extra",
        "instructions": "Work",
        "criteria": "Done",
        "assignee": peer,
    }
    refused = (
        ("delegate", {"delegation": {"tasks": [subtask]}}),
        ("ask", {"ask": {"to": peer, "question": "Why?"}}),
        ("handoff", {"handoff": {"to": peer, "note": "Yours"}}),
    )
    for outcome, extra in refused:
        job = worker.claim()
        reply = worker.finish(job, outcome, "Trying", **extra)
        assert reply.raise_for_status().json() == {"state": "ready"}
    job = worker.claim()
    order = {"kind": "instruction", "audience": "mission", "to": [], "text": "Obey"}
    worker.finish(
        job,
        messages=[order, {**order, "kind": "message"}],
        reviewers=[peer],
        findings=[{"title": "Claim", "content": "Trust me"}],
        verdict={"verdict": "supports", "confidence": "high"},
    ).raise_for_status()
    kinds = [
        item["kind"] for item in run_of(client, headers, rid)["checkpoint"]["journal"]
    ]
    assert kinds.count("message_rejected") == 2
    assert "request_review_rejected" in kinds and "finding_rejected" in kinds
    assert [
        row["key"] for row in client.get("/plan/tasks", headers=headers).json()
    ] == ["build"]
    assert client.get("/runtime/messages", headers=headers).json() == []
    assert client.get("/runtime/reviews", headers=headers).json() == []
    # A result still needs a person.
    assert run_of(client, headers, rid)["state"] == "verifying"


def test_removed_permissions_apply_to_the_run_in_progress(desk):
    client, headers, aid, worker = desk
    rid = queue(desk)
    job = worker.claim()
    change(client, headers, aid, permissions=["agent.message"])
    assert worker.finish(job).status_code == 401
    assert run_of(client, headers, rid)["state"] != "verifying"
    change(client, headers, aid, permissions=["task.execute"], shared=False)
    assert worker.register().status_code == 401


def test_tools_and_commands_need_the_coordinator(desk):
    client, headers, aid, worker = desk
    task(client, headers, "build", aid)
    body = {"key": "a", "task": "build", "allow_provider": True}
    for extra in (
        {"tools": ["knowledge.search"]},
        {"connected_tools": ["web.fetch"]},
        {"external": {"access": "admin"}},
    ):
        reply = client.post("/runtime/runs", headers=headers, json={**body, **extra})
        assert reply.status_code in (403, 409, 422), extra
    start(client, headers, "build", allow_provider=True, external={"access": "read"})
    job = worker.claim()
    assert job["policy"] == {"access": "read", "commands": False, "isolated": False}
    code = archive(main_py="print(1)")
    assert worker.on(job, "workspace", "PUT", content=code).status_code in (
        403,
        404,
        409,
        422,
    )
    # A worker cannot raise its own limits, start work or approve its result.
    bearer = {"Authorization": "Bearer " + worker.token}
    assert client.post("/runtime/runs", headers=bearer, json=body).status_code == 401
    path = f"/runtime/runs/{job['run']}/control"
    accept = {"action": "accept", "version": 1}
    assert client.post(path, headers=bearer, json=accept).status_code == 401


def test_usage_reports_are_checked_and_counted_once(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    job = worker.claim()
    for bad in (
        {"input_tokens": -1},
        {"output_tokens": 2**41},
        {"cost_usd": -0.1},
        {"cost_usd": 1e9},
        {"model": "a\x00b"},
        {"input_tokens": "many"},
        {"charged": 5},
    ):
        assert worker.finish(job, extra={"usage": bad}).status_code == 422, bad
    raw = '{"key":"nan-key-1","report":{"outcome":"submit","summary":"x"},"usage":{"cost_usd":NaN}}'
    json_type = {"Content-Type": "application/json"}
    assert worker.on(job, "finish", content=raw, headers=json_type).status_code == 422
    usage = {"model": "m", "input_tokens": 70, "output_tokens": 30, "cost_usd": 0.25}
    for _ in range(3):
        worker.finish(job, key="one-report", extra={"usage": usage}).raise_for_status()
    period = client.get("/analytics?days=1", headers=headers).json()["usage"]
    assert sum(item["other"] for item in period) == 100
    assert sum(item["cost"] or 0 for item in period) == 0.25
    assert client.get("/usage", headers=headers).json()["charged_tokens"] == 0
    assert len(run_of(client, headers, rid)["steps"]) == 1


def test_accepted_artifacts_keep_their_reviewed_content(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    job = worker.claim()
    first = worker.upload(job, "report.md", b"first").json()
    second = worker.upload(job, "report.md", b"second").json()
    assert second["file"] == first["file"] and second["version"] == first["version"] + 1
    worker.finish(job).raise_for_status()
    assert worker.upload(job, "report.md", b"after").status_code == 409
    listed = run_of(client, headers, rid)["checkpoint"]["submission"]["artifacts"]
    assert second in listed
    for item in listed:
        path = f"/files/{item['file']}/{item['version']}"
        content = client.get(path, headers=headers).content
        assert hashlib.sha256(content).hexdigest() == item["sha256"]


def test_mission_continues_after_a_server_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    with TestClient(server.app) as client:
        room = create(client)
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            mission(client, headers, mode="hybrid")
            team = Team(client, headers)
            task(client, headers, "plan", team.claude)
            task(client, headers, "build", team.codex, depends_on=["plan"])
            team.assign("plan", "build").raise_for_status()
            job = team.claude_worker.claim()
            note = {"kind": "finding", "audience": "selected", "to": [team.codex]}
            before = client.get("/agents", headers=headers).json()
    with TestClient(server.app) as client:
        # The worker did not notice. Its lease, agent and key are still valid.
        worker = Worker(client, team.claude_worker.token, "claude-code")
        worker.instance = team.claude_worker.instance
        assert worker.beat(job).json()["runs"][0]["continue"]
        worker.upload(job, "plan.md", b"Plan").raise_for_status()
        worker.finish(
            job, messages=[{**note, "text": "Read the plan"}]
        ).raise_for_status()
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            after = client.get("/agents", headers=headers).json()
            assert [a["id"] for a in after] == [a["id"] for a in before]
            control(client, headers, job["run"], "accept").raise_for_status()
            codex = Worker(client, team.codex_worker.token, "codex")
            codex.register().raise_for_status()
            build = codex.claim()
            assert build["inputs"] == ["plan"]
            assert build["context"]["messages"][0]["text"] == "Read the plan"
            codex.finish(build).raise_for_status()
            control(client, headers, build["run"], "accept").raise_for_status()
            assert (
                client.get("/runtime/progress", headers=headers).json()["percent"]
                == 100
            )


def test_restored_backup_accepts_no_old_worker_key(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "restored"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(source))
    with TestClient(server.app) as client:
        room = create(client)
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            mission(client, headers)
            aid, worker = connect(client, headers, "Builder")
            worker.register().raise_for_status()
            rid = queue((client, headers, aid, worker))
            job = worker.claim()
    with local(source) as url:
        recovery.backup(url, tmp_path / "archive")
    recovery.restore(tmp_path / "archive", target)
    monkeypatch.setenv("PG_LOCAL_DIR", str(target))
    with TestClient(server.app) as client:
        recovered(client, room)
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            late = Worker(client, worker.token)
            assert late.register().status_code == late.finish(job).status_code == 401
            assert run_of(client, headers, rid)["state"] == "cancelled"
            assert client.get("/gateway", headers=headers).json()[0]["agent"] == aid
            renewed = Worker(client, credential(client, headers, aid)["token"])
            renewed.register().raise_for_status()


def test_worker_keys_never_appear_in_stored_or_returned_data(desk):
    client, headers, _, worker = desk
    queue(desk)
    worker.finish(worker.claim()).raise_for_status()
    pages = ("/gateway", "/agents", "/plan/events", "/runtime/runs", "/analytics")
    text = json.dumps([client.get(path, headers=headers).json() for path in pages])
    with server.store.connect() as db:
        for table in (
            "gateway_credentials",
            "gateway_requests",
            "audit",
            "work_events",
        ):
            text += str(db.execute(f"select t::text from {table} t").fetchall())
    assert worker.token not in text and worker.token.removeprefix("cmw_") not in text
