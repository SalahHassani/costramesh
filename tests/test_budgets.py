"""Reservations: no two attempts are promised the same money, and every one is settled."""

import json
import threading

import pytest
from gateway_worker import WORK, Worker, connect
from office_team import agent, control, mission, owner, start, submit, task
from old_schema import back_to
from test_agent_runtime import wait_state
from test_ledger import USED, events, limit, spending
from test_membership import create

import ledger
import model_adapters
import schema
import server


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder", WORK)
        worker.runtime, worker.slots = "claude-code", 4
        worker.register().raise_for_status()
        yield client, headers, aid, worker


def queue(desk, *keys, **values):
    client, headers, aid, _ = desk
    found = []
    for key in keys:
        task(client, headers, key, aid)
        found.append(start(client, headers, key, allow_provider=True, **values))
    return found


def attempts(client, headers, **query):
    found = client.get("/usage/attempts", headers=headers, params=query)
    return found.raise_for_status().json()


def run(client, headers, rid):
    return client.get(f"/runtime/runs/{rid}", headers=headers).json()


def use(worker, job, **usage):
    body = {"usage": {**USED, **usage}}
    worker.on(job, "usage", json=body).raise_for_status()


def test_attempts_at_the_same_time_never_share_a_remainder(desk):
    client, headers, _, worker = desk
    limit(client, headers, amount_usd=12).raise_for_status()
    queue(desk, "one", "two", "three", "four")
    found: list = []
    threads = [
        threading.Thread(target=lambda: found.append(worker.claim())) for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    jobs = [job for job in found if job]
    promised = sorted(job["budget_usd"] for job in jobs)
    # Five each for the first two, and the last two dollars for the third.
    assert promised == [2, 5, 5]
    assert float(spending(client, headers)["reserved"]["amount_usd"]) == 12
    # The fourth waits for the others and is not stopped.
    assert [
        item["state"]
        for item in client.get("/runtime/runs", headers=headers).json()
        if item["state"] != "running"
    ] == ["ready"]
    assert worker.claim() is None
    assert len(events(client, headers, "usage.waiting")) == 1
    # What an attempt did not need becomes free when its usage is known.
    use(worker, jobs[0], cost_usd=0.5)
    worker.finish(jobs[0]).raise_for_status()
    assert worker.claim()["budget_usd"] == pytest.approx(jobs[0]["budget_usd"] - 0.5)


def test_failed_and_cancelled_attempts_give_back_what_they_held(desk):
    client, headers, _, worker = desk
    limit(client, headers, amount_usd=5).raise_for_status()
    [rid] = queue(desk, "one")
    job = worker.claim()
    assert attempts(client, headers, state="held")[0]["reserved_usd"] == 5
    worker.on(job, "stop", json={"key": "stop-one", "reason": "Crash"})
    [lost] = attempts(client, headers)
    assert (lost["state"], lost["amount_usd"]) == ("unknown", None)
    assert lost["closed"] and float(lost["reserved_usd"]) == 5
    assert spending(client, headers)["reserved"]["attempts"] == 0
    # The report of the lost attempt arrives late and still counts.
    use(worker, job, cost_usd=1.5)
    assert attempts(client, headers)[0]["state"] == "settled"
    job = worker.claim()
    assert job["budget_usd"] == 3.5
    control(client, headers, rid, "cancel").raise_for_status()
    use(worker, job, cost_usd=0.25)
    [mine] = spending(client, headers)["limits"]
    assert float(mine["reported_usd"]) == 1.75 and mine["unknown_attempts"] == 0
    assert mine["held_usd"] == 0


def test_history_decides_what_an_attempt_needs(desk):
    client, headers, _, worker = desk
    for number in range(3):
        queue(desk, f"task{number}")
        job = worker.claim()
        use(worker, job, cost_usd=2, input_tokens=9_000)
        worker.finish(job).raise_for_status()
    limit(client, headers, amount_usd=20).raise_for_status()
    queue(desk, "next")
    job = worker.claim()
    # Three times what nine of ten attempts needed.
    assert job["budget_usd"] == 6
    [held] = attempts(client, headers, state="held")
    assert (held["estimate"], held["reserved_tokens"]) == ("history", 9_010)
    worker.finish(job).raise_for_status()
    limit(client, headers, amount_usd=7).raise_for_status()
    [rid] = queue(desk, "last")
    assert worker.claim() is None
    found = run(client, headers, rid)
    assert found["state"] == "paused"
    assert "may need 2" in found["checkpoint"]["reason"]


@pytest.mark.parametrize(
    "scope,subject",
    [("mission", None), ("agent", "agent"), ("task", "one"), ("provider", "anthropic")],
)
def test_every_level_has_its_own_budget(desk, scope, subject):
    client, headers, aid, worker = desk
    subject = aid if subject == "agent" else subject
    [rid] = queue(desk, "one")
    reply = limit(client, headers, scope=scope, subject=subject, attempts=1)
    reply.raise_for_status()
    job = worker.claim()
    worker.on(job, "stop", json={"key": "stop-one", "reason": "Crash"})
    assert worker.claim() is None
    found = run(client, headers, rid)
    assert found["state"] == "paused"
    assert f"limit of this {scope} is reached" in found["checkpoint"]["reason"]


def test_a_task_budget_leaves_other_tasks_alone(desk):
    client, headers, _, worker = desk
    queue(desk, "one")
    limit(client, headers, scope="task", subject="one", tokens=50).raise_for_status()
    assert worker.claim()["task"] == "one"
    queue(desk, "two")
    assert worker.claim()["task"] == "two"
    for scope, subject in (("task", "none"), ("agent", "not-an-id"), ("provider", "x")):
        reply = limit(client, headers, scope=scope, subject=subject, tokens=1)
        assert reply.status_code in (404, 422)


def test_time_and_requests_are_limited_for_agents_that_report_nothing(desk):
    client, headers, aid, _ = desk
    remote = Worker(client, desk[3].token, runtime="a2a")
    remote.register().raise_for_status()
    limit(client, headers, scope="agent", subject=aid, seconds=60, requests=5)
    [rid] = queue(desk, "one")
    job = remote.claim()
    assert job["limits"]["requests"] == 5 and 0 < job["limits"]["seconds"] <= 60
    assert remote.beat(job).json()["runs"][0]["continue"]
    remote.on(job, "usage", json={"usage": {"requests": 5}}).raise_for_status()
    # The server ends an attempt over its time, whatever its worker does.
    with server.store.connect() as db:
        db.execute("update usage_records set created=created-interval '2 minutes'")
    [answer] = remote.beat(job).json()["runs"]
    assert not answer["continue"] and "time" in answer["reason"]
    assert run(client, headers, rid)["state"] == "failed"
    [mine] = spending(client, headers)["limits"]
    assert (mine["used_requests"], mine["unknown_attempts"]) == (5, 1)
    assert mine["used_seconds"] >= 120


def test_work_of_unknown_cost_needs_what_its_rule_says(desk, monkeypatch):
    client, headers, aid, claude = desk
    monkeypatch.setenv(
        "MESH_MODEL_PRICES", json.dumps({"known": {"input": 1, "output": 1}})
    )

    def rule(value, **values):
        body = {"unknown_cost": value, **values}
        return client.put("/usage/policy", headers=headers, json=body)

    rule("approve").raise_for_status()
    remote = Worker(client, claude.token, runtime="codex")
    remote.register().raise_for_status()
    [rid] = queue(desk, "one")
    assert remote.claim() is None
    found = run(client, headers, rid)
    assert found["state"] == "paused" and found["checkpoint"]["cost_review"]
    # Going on without the approval changes nothing.
    control(client, headers, rid, "resume").raise_for_status()
    assert remote.claim() is None
    control(client, headers, rid, "approve_cost").raise_for_status()
    assert remote.claim()["run"] == rid
    assert run(client, headers, rid)["checkpoint"]["cost_approved"] == "Owner"
    assert control(client, headers, rid, "approve_cost").status_code == 409
    # Approved when the work was given out, and a tool that reports its cost.
    [ahead] = queue(desk, "two", allow_unknown_cost=True)
    other = Worker(client, claude.token, runtime="codex")
    other.register().raise_for_status()
    assert other.claim()["run"] == ahead
    rule("refuse", agent=aid).raise_for_status()
    [third] = queue(desk, "three")
    assert claude.claim()["run"] == third
    [last] = queue(desk, "four")
    third_worker = Worker(client, claude.token, runtime="codex")
    third_worker.register().raise_for_status()
    assert third_worker.claim() is None
    assert "not allowed" in run(client, headers, last)["checkpoint"]["reason"]
    assert spending(client, headers)["unknown_cost"] == {
        "sandbox": "approve",
        aid: "refuse",
    }
    key = {"Authorization": f"Bearer {claude.token}"}
    assert client.get("/usage/attempts", headers=key).status_code in (401, 403)
    body = {"unknown_cost": "allow"}
    reply = client.put("/usage/policy", headers=key, json=body)
    assert reply.status_code in (401, 403)
    rule(None, agent=aid).raise_for_status()
    assert spending(client, headers)["unknown_cost"] == {"sandbox": "approve"}


def test_native_calls_are_reserved_and_released(client, monkeypatch):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        ada = agent(client, headers, "Ada", provider="ollama", model="local-model")
        during: list = []

        def complete(*_):
            during.append(attempts(client, headers, state="held"))
            return model_adapters.Completion(json.dumps(submit("Done")), 90, 10)

        monkeypatch.setattr(model_adapters, "complete", complete)
        task(client, headers, "one", ada)
        rid = start(client, headers, "one", allow_provider=True)
        wait_state(client, headers, rid, "verifying")
        [[held]] = during
        assert (held["estimate"], held["task"], held["requests"]) == ("bound", "one", 1)
        assert held["reserved_tokens"] > 100
        [done] = attempts(client, headers)
        assert (done["state"], done["used_tokens"]) == ("settled", 100)

        def refuse(*_):
            raise model_adapters.Rejected

        monkeypatch.setattr(model_adapters, "complete", refuse)
        task(client, headers, "two", ada)
        rid = start(client, headers, "two", allow_provider=True)
        wait_state(client, headers, rid, "failed")
        assert attempts(client, headers)[0]["state"] == "released"
        assert spending(client, headers)["reserved"]["attempts"] == 0
        assert spending(client, headers)["totals"]["unpriced_attempts"] == 1


def test_reservations_survive_a_restart_and_an_upgrade(desk):
    client, headers, _, worker = desk
    limit(client, headers, amount_usd=5).raise_for_status()
    queue(desk, "one")
    job = worker.claim()
    before = attempts(client, headers)
    with server.store.connect() as db:
        # Nothing about it is in memory, so a new process reads the same.
        room = db.execute("select room from usage_records").fetchone()[0]
        assert ledger.limits(db, room)[0]["held_usd"] == 5
        back_to(db, 30)
    with server.store.connect() as db:
        schema.migrate(db, 30)
    [after] = attempts(client, headers)
    assert (after["state"], after["task"]) == ("held", "one")
    assert after["provider"] == before[0]["provider"] == "anthropic"
    use(worker, job, cost_usd=1)
    worker.finish(job).raise_for_status()
    [done] = attempts(client, headers)
    assert done["state"] == "settled" and done["closed"]


def test_guesses_must_be_positive(monkeypatch):
    for name, value in (("MESH_ATTEMPT_USD", "0"), ("MESH_ATTEMPT_TOKENS", "many")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match="must be positive"):
            ledger.guesses()
        monkeypatch.delenv(name)
    assert ledger.guesses() == (50_000, 5)
