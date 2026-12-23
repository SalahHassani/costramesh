"""One sandbox's gateway, from worker connection to a reviewed result."""

import json
import time

import pytest
from gateway_worker import Worker, archive, connect, credential
from office_team import control, events, mission, owner, start, task
from test_membership import create, key_join

import server


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder")
        task(client, headers, "build", aid)
        worker.register().raise_for_status()
        yield client, headers, aid, worker


def expire(rid):
    with server.store.connect() as db:
        db.execute(
            "update agent_runs set deadline=clock_timestamp()-interval '1 second' where id=%s",
            (rid,),
        )


def run_of(client, headers, rid):
    return client.get(f"/runtime/runs/{rid}", headers=headers).raise_for_status().json()


def wait(client, headers, rid, state):
    for _ in range(100):
        run = run_of(client, headers, rid)
        if run["state"] == state:
            return run
        time.sleep(0.1)
    pytest.fail(f"Run stayed {run['state']}")


def test_worker_completes_a_reviewed_task(desk):
    client, headers, _aid, worker = desk
    assert worker.claim() is None
    rid = start(client, headers, "build", allow_provider=True)
    job = worker.claim(key="claim-key-1")
    assert job == worker.claim(key="claim-key-1")
    assert (job["run"], job["attempt"]) == (rid, 1)
    assert job["policy"] == {"access": "write", "commands": False, "isolated": False}
    assert job["context"]["instructions"] == "Do work"
    assert worker.claim() is None
    assert worker.beat(job).json()["runs"][0]["continue"]
    worker.on(
        job, "progress", json={"note": "Reading", "session": "abc-1"}
    ).raise_for_status()
    first = worker.upload(job, "notes.md", b"hello").raise_for_status().json()
    assert worker.upload(job, "notes.md", b"hello").json() == first
    done = worker.finish(job, key="finish-key-1").raise_for_status().json()
    assert done == {"state": "verifying"}
    assert worker.finish(job, key="finish-key-1").json() == done
    assert worker.finish(job).status_code == 409
    run = run_of(client, headers, rid)
    assert run["checkpoint"]["submission"]["artifacts"] == [first]
    assert run["steps"][0]["receipt"]["input_tokens"] == 1200
    assert client.get("/usage", headers=headers).json()["charged_tokens"] == 0
    assert (
        events(client, headers, "agent.run.progress")[0]["payload"]["note"] == "Reading"
    )
    control(client, headers, rid, "accept").raise_for_status()
    row = client.get("/plan/tasks", headers=headers).json()[0]
    assert (row["status"], row["result"]) == ("completed", "Done")


def test_revoked_and_foreign_credentials_have_no_access(desk):
    client, headers, aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    state = client.get("/gateway", headers=headers).json()
    assert "token" not in json.dumps(state) and worker.token not in json.dumps(state)
    cid = state[0]["credentials"][0]["id"]
    other = create(client, "Other")
    with client.websocket_connect("/stream") as ws:
        foreign, _ = key_join(ws, other, "Other", other["api_key"], True)
        mission(client, foreign)
        outsider, stranger = connect(client, foreign, "Builder")
        stranger.register().raise_for_status()
        path = f"/gateway/agents/{aid}"
        assert client.get("/gateway", headers=foreign).json()[0]["agent"] == outsider
        assert (
            client.post(path + "/credentials", headers=foreign, json={}).status_code
            == 404
        )
        assert (
            client.delete(f"{path}/credentials/{cid}", headers=foreign).status_code
            == 404
        )
        assert stranger.on(job, "progress", json={"note": "x"}).status_code == 404
        assert stranger.finish(job).status_code == 404
        assert stranger.claim() is None
    # A worker credential opens no ordinary API, and a member session opens no worker API.
    bearer = {"Authorization": "Bearer " + worker.token}
    assert client.get("/plan/tasks", headers=bearer).status_code == 401
    session = Worker(client, headers["Authorization"].removeprefix("Bearer "))
    assert session.register().status_code == 401
    client.delete(f"{path}/credentials/{cid}", headers=headers).raise_for_status()
    for response in (
        worker.beat(job),
        worker.register(),
        worker.finish(job),
        worker.upload(job, "late.txt", b"x"),
    ):
        assert response.status_code == 401
    assert run_of(client, headers, rid)["state"] == "ready"
    replacement = Worker(client, credential(client, headers, aid)["token"])
    replacement.register().raise_for_status()
    again = replacement.claim()
    assert (again["run"], again["attempt"]) == (rid, 2)
    assert worker.finish(job).status_code == 401
    assert (
        replacement.on(
            {**again, "lease": job["lease"]}, "progress", json={}
        ).status_code
        == 409
    )


def test_lost_worker_is_fenced_and_attempts_are_limited(desk):
    client, headers, _aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True, max_steps=2)
    first = worker.claim()
    worker.on(first, "progress", json={"session": "session-1"}).raise_for_status()
    expire(rid)
    wait(client, headers, rid, "ready")
    assert not worker.beat(first).json()["runs"][0]["continue"]
    assert worker.finish(first).status_code == 409
    second = worker.claim()
    assert (second["attempt"], second["session"]) == (2, "session-1")
    # A restarted worker gives its old run back. No attempt is left, so the run fails.
    restarted = Worker(client, worker.token, instance=worker.instance)
    assert restarted.register().json()["released"] == [rid]
    run = wait(client, headers, rid, "failed")
    assert [step["state"] for step in run["steps"]] == ["interrupted"] * 2
    assert (
        client.get("/gateway", headers=headers).json()[0]["workers"][0]["connections"]
        == 2
    )


def test_pause_cancel_and_mission_stop_end_the_lease(desk):
    client, headers, aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    assert control(client, headers, rid, "pause").json()["state"] == "paused"
    assert worker.finish(job).status_code == 409
    assert worker.claim() is None
    control(client, headers, rid, "resume").raise_for_status()
    client.put(
        f"/gateway/agents/{aid}/pause", headers=headers, json={"paused": True}
    ).raise_for_status()
    assert worker.claim() is None
    client.put(
        f"/gateway/agents/{aid}/pause", headers=headers, json={"paused": False}
    ).raise_for_status()
    job = worker.claim()
    client.put("/operations/stop", headers=headers, json={"halted": True})
    answer = worker.beat(job).json()["runs"][0]
    assert answer["reason"] == "The mission was stopped."
    assert worker.claim() is None
    client.put("/operations/stop", headers=headers, json={"halted": False})
    job = worker.claim()
    assert control(client, headers, rid, "cancel").json()["state"] == "cancelled"
    assert not worker.beat(job).json()["runs"][0]["continue"]
    assert client.get("/plan/tasks", headers=headers).json()[0]["status"] == "waiting"


def test_question_block_and_failed_start(desk):
    client, headers, aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    worker.finish(job, "question", "Which port?").raise_for_status()
    question = client.get("/plan/questions", headers=headers).json()[0]
    assert (question["question"], question["agent"]) == ("Which port?", aid)
    client.post(
        f"/plan/questions/{question['id']}", headers=headers, json={"answer": "8080"}
    ).raise_for_status()
    job = worker.claim()
    assert job["context"]["recent_checkpoints"][-1]["text"] == "8080"
    stop = {
        "key": "stop-key-1",
        "reason": "The runtime is not signed in.",
        "retry": False,
    }
    assert worker.on(job, "stop", json=stop).json() == {"state": "failed"}
    assert worker.on(job, "stop", json=stop).json() == {"state": "failed"}
    assert worker.on(job, "stop", json={**stop, "reason": "x"}).status_code == 409
    control(client, headers, rid, "retry").raise_for_status()
    worker.finish(worker.claim(), "blocked", "No access").raise_for_status()
    assert run_of(client, headers, rid)["checkpoint"]["reason"] == "No access"


def test_admission_requires_consent_credential_and_ownership(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder")
        task(client, headers, "build", aid)
        body = {"key": "a", "task": "build"}

        def attempt(**values):
            return client.post(
                "/runtime/runs", headers=headers, json={**body, **values}
            ).status_code

        assert attempt() == 403
        assert attempt(allow_provider=True, tools=["count_words"]) == 422
        cid = client.get("/gateway", headers=headers).json()[0]["credentials"][0]["id"]
        client.delete(f"/gateway/agents/{aid}/credentials/{cid}", headers=headers)
        assert attempt(allow_provider=True) == 409
        worker.token = credential(client, headers, aid, hours=1)["token"]
        with server.store.connect() as db:
            db.execute(
                "update gateway_credentials set expires=now()-interval '1 second' where revoked is null"
            )
        assert worker.register().status_code == 401
        assert attempt(allow_provider=True) == 409
        # Changing the profile away from an external runtime ends every credential.
        worker.token = credential(client, headers, aid)["token"]
        worker.register().raise_for_status()
        profile = next(
            item
            for item in client.get("/agents", headers=headers).json()
            if item["id"] == aid
        )
        assert (profile["status"], profile["runtime"]) == ("reserved", "fixture")
        client.put(
            f"/agents/{aid}",
            headers=headers,
            json={"name": "Builder", "shared": True, "revision": profile["revision"]},
        ).raise_for_status()
        assert worker.register().status_code == 401


def test_workspace_changes_and_findings(desk):
    client, headers, aid, worker = desk
    project = (
        client.post(
            "/projects?name=app", headers=headers, content=archive(app_py="x = 1\n")
        )
        .raise_for_status()
        .json()
    )
    wid = (
        client.post(
            f"/projects/{project['id']}/workspaces",
            headers=headers,
            json={"task": "build", "agent": aid, "profile": "python"},
        )
        .raise_for_status()
        .json()["id"]
    )
    rid = start(client, headers, "build", allow_provider=True, publish_findings=True)
    job = worker.claim()
    assert job["workspace"]["id"] == wid
    assert worker.on(job, "workspace", "GET").headers["X-Revision"] == "0"
    changed = archive(app_py="x = 2\n", tests__test_app_py="ok\n")

    def put(data, base):
        return worker.on(
            job, "workspace", "PUT", content=data, headers={"X-Base": str(base)}
        )

    assert put(b"not a zip", 0).status_code == 422
    assert put(changed, 0).json()["revision"] == 1
    assert put(changed, 0).json()["changed"] is False
    assert put(archive(app_py="x = 3\n"), 0).status_code == 409
    worker.finish(
        job,
        findings=[{"title": "Port", "content": "It uses 8080."}],
        evidence=["not-an-id"],
    ).raise_for_status()
    submission = run_of(client, headers, rid)["checkpoint"]["submission"]
    assert submission["workspace"] == {"id": wid, "revision": 1}
    assert len(submission["evidence"]) == 1
    detail = client.get(f"/projects/workspaces/{wid}", headers=headers).json()
    assert [item["path"] for item in detail["changes"]] == [
        "app.py",
        "tests/test_app.py",
    ]
    assert detail["history"][-1]["author"] == f"agent:{aid}"
    control(client, headers, rid, "revise", message="Read only now").raise_for_status()
    control(client, headers, rid, "cancel").raise_for_status()
    start(
        client,
        headers,
        "build",
        key="second",
        allow_provider=True,
        external={"access": "read"},
    )
    job = worker.claim()
    assert put(archive(app_py="x = 4\n"), 1).status_code == 403


def test_agent_cannot_replace_a_persons_file(desk):
    client, headers, _aid, worker = desk
    client.post(
        "/files", headers={**headers, "X-Filename": "plan.md"}, content=b"mine"
    ).raise_for_status()
    start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    assert worker.upload(job, "plan.md", b"theirs").status_code == 409
    assert worker.upload(job, "../plan.md", b"x").status_code == 400
    assert worker.upload(job, "out.md", b"1").json()["version"] == 1
    assert worker.upload(job, "out.md", b"2").json()["version"] == 2


def test_owner_revocation_ends_external_work(desk):
    client, headers, _aid, worker = desk
    start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    with server.store.connect() as db:
        db.execute("update member_keys set expires=now()")
    assert worker.finish(job).status_code == 401
