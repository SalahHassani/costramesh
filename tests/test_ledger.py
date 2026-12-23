"""Usage records and limits: every attempt counted once, and no number under a wrong name."""

import json
import threading

import httpx
import pytest
from gateway_worker import WORK, connect
from office_team import control, mission, owner, start, submit, task
from test_external_worker import desk as local_desk
from test_membership import create

import ledger
import schema
import server
from bridges.runtimes import Options

__all__ = ["local_desk"]
USED = {"model": "m", "input_tokens": 90, "output_tokens": 10}


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder", WORK)
        worker.register().raise_for_status()
        yield client, headers, aid, worker


def queue(desk, key="work", **values):
    client, headers, aid, _ = desk
    task(client, headers, key, aid)
    return start(client, headers, key, allow_provider=True, **values)


def spending(client, headers):
    return client.get("/usage/spending", headers=headers).raise_for_status().json()


def limit(client, headers, **values):
    return client.put("/usage/limits", headers=headers, json=values)


def report(worker, job, **usage):
    reply = worker.on(job, "usage", json={"usage": {**USED, **usage}})
    return reply.raise_for_status().json()["recorded"]


def events(client, headers, kind):
    found = client.get("/plan/events", headers=headers).json()
    return [item["payload"] for item in found if item["kind"] == kind]


def test_failed_and_stopped_attempts_are_counted_once(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    first = worker.claim()
    assert spending(client, headers)["totals"]["unreported_attempts"] == 1
    # The attempt fails. Its usage arrives after the lease ended, and is sent again.
    worker.on(
        first, "stop", json={"key": "stop-one-1", "reason": "Crashed"}
    ).raise_for_status()
    assert report(worker, first, cost_usd=0.25)
    assert not report(worker, first, cost_usd=9)
    second = worker.claim()
    control(client, headers, rid, "cancel").raise_for_status()
    assert report(worker, second, cost_usd=0.5)
    found = spending(client, headers)
    assert float(found["totals"]["reported_usd"]) == 0.75
    assert found["totals"]["unreported_attempts"] == 0
    (agent,) = found["agents"]
    assert (agent["attempts"], agent["input_tokens"]) == (2, 180)
    # The report that ends a run counts once with the usage sent before it.
    queue(desk, "other")
    third = worker.claim()
    assert report(worker, third, cost_usd=0.1)
    worker.finish(third, extra={"usage": {**USED, "cost_usd": 0.1}}).raise_for_status()
    assert float(spending(client, headers)["totals"]["reported_usd"]) == 0.85
    period = client.get("/analytics?days=1", headers=headers).json()["usage"]
    assert sum(item["cost"] or 0 for item in period) == pytest.approx(0.85)
    assert sum(item["other"] for item in period) == 300


def test_another_agent_cannot_report_for_an_attempt(desk):
    client, headers, _, worker = desk
    queue(desk)
    job = worker.claim()
    _, stranger = connect(client, headers, "Stranger", WORK)
    assert not report(stranger, job, cost_usd=100)
    assert report(worker, job)


def test_estimates_unknowns_and_statements_keep_their_names(desk, monkeypatch):
    client, headers, _, worker = desk
    prices = {"m": {"input": 2, "cached_input": 0.5, "output": 10}}
    monkeypatch.setenv("MESH_MODEL_PRICES", json.dumps(prices))
    cases: list[dict] = [
        {"cached_input_tokens": 40},
        {"model": "other"},
        {"cost_usd": 0.5},
    ]
    for number, usage in enumerate(cases):
        queue(desk, f"task{number}")
        assert report(worker, worker.claim(), **usage)
        control(
            client,
            headers,
            client.get("/runtime/runs", headers=headers).json()[0]["id"],
            "cancel",
        )
    # 50 fresh, 40 cached and 10 output tokens.
    assert ledger.estimate("m", 90, 40, 10) == ledger.Decimal("0.00022")
    statement = {
        "key": "invoice-2026-12",
        "basis": "invoiced",
        "provider": "Anthropic",
        "starts": "2000-01-01",
        "ends": "2100-01-01",
        "amount_usd": "0.70",
    }
    for _ in range(2):
        found = client.post("/usage/statements", headers=headers, json=statement)
        assert found.status_code == 201
    changed = {**statement, "amount_usd": "7"}
    path = "/usage/statements"
    assert client.post(path, headers=headers, json=changed).status_code == 409
    backwards = {**statement, "key": "another-key", "ends": "1999-01-01"}
    assert client.post(path, headers=headers, json=backwards).status_code == 422
    totals = found.json()["totals"]
    assert {
        name: value and float(value)
        for name, value in totals.items()
        if name.endswith("_usd")
    } == {
        "reported_usd": 0.5,
        "estimated_usd": 0.00022,
        "confirmed_usd": None,
        "invoiced_usd": 0.7,
    }
    assert totals["unpriced_attempts"] == 1
    (shown,) = found.json()["statements"]
    assert float(shown["recorded_reported_usd"]) == 0.5
    assert shown["recorded_unpriced_attempts"] == 1


def test_limits_warn_then_stop_external_work(desk):
    client, headers, aid, worker = desk
    limit(client, headers, amount_usd=1, warn_percent=50).raise_for_status()
    queue(desk, "one")
    waiting = queue(desk, "two")
    job = worker.claim()
    assert job["budget_usd"] == 1
    report(worker, job, cost_usd=0.6)
    worker.finish(job).raise_for_status()
    assert [item["percent"] for item in events(client, headers, "usage.warning")] == [
        60
    ]
    assert not events(client, headers, "usage.limit_reached")
    job = worker.claim()
    assert job["budget_usd"] == pytest.approx(0.4)
    report(worker, job, cost_usd=0.5)
    worker.finish(job).raise_for_status()
    assert len(events(client, headers, "usage.warning")) == 1
    assert len(events(client, headers, "usage.limit_reached")) == 1
    third = queue(desk, "three")
    assert worker.claim() is None
    run = client.get(f"/runtime/runs/{third}", headers=headers).json()
    assert run["state"] == "paused" and "mission is reached" in json.dumps(run)
    assert waiting != third
    # A person raises the limit and lets the run continue.
    limit(client, headers, amount_usd=5).raise_for_status()
    control(client, headers, third, "resume").raise_for_status()
    assert worker.claim()["run"] == third
    # An agent's own limit counts only its own work.
    limit(client, headers, scope="agent", subject=aid, tokens=200).raise_for_status()
    queue(desk, "four")
    assert worker.claim() is None


def test_worker_limit_leaves_the_run_for_another_worker(desk):
    client, headers, aid, worker = desk
    reply = limit(client, headers, scope="worker", subject=worker.instance, tokens=100)
    assert reply.status_code == 200
    queue(desk, "one")
    job = worker.claim()
    report(worker, job)
    worker.finish(job).raise_for_status()
    rid = queue(desk, "two")
    assert worker.claim() is None
    assert (
        client.get(f"/runtime/runs/{rid}", headers=headers).json()["state"] == "ready"
    )
    assert (
        limit(client, headers, scope="worker", subject=aid, tokens=1).status_code == 404
    )
    assert limit(client, headers, scope="agent", tokens=1).status_code == 422
    assert limit(client, headers, scope="mission", tokens=-1).status_code == 422
    limit(client, headers, scope="worker", subject=worker.instance).raise_for_status()
    assert worker.claim()["run"] == rid


def test_mission_limit_covers_native_agents(client, monkeypatch):
    from office_team import agent
    from test_agent_runtime import wait_state

    import model_adapters

    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        ada = agent(client, headers, "Ada", provider="ollama", model="local-model")
        reply = model_adapters.Completion(json.dumps(submit("Done")), 90, 10)
        monkeypatch.setattr(model_adapters, "complete", lambda *_: reply)
        task(client, headers, "one", ada)
        rid = start(client, headers, "one", allow_provider=True)
        wait_state(client, headers, rid, "verifying")
        found = spending(client, headers)["agents"][0]
        assert (found["runtime"], found["input_tokens"]) == ("native", 90)
        limit(client, headers, tokens=1).raise_for_status()
        task(client, headers, "two", ada)
        rid = start(client, headers, "two", allow_provider=True)
        run = wait_state(client, headers, rid, "failed")
        assert "usage limit of this mission" in json.dumps(run)


def test_only_coordinators_see_and_change_limits(desk):
    client, headers, _, worker = desk
    key = {"Authorization": f"Bearer {worker.token}"}
    assert client.get("/usage/spending", headers=key).status_code in (401, 403)
    assert limit(client, key, tokens=5).status_code in (401, 403)
    assert not spending(client, headers)["limits"]


def test_local_worker_reports_a_stopped_tool_and_repeats_after_a_failure(local_desk):
    desk = local_desk
    rid = desk.ask("hang", "HANG")
    worker = desk.worker(timeout=2, options=Options(model="scripted"))
    send = worker.gateway.send

    def broken(method, path, *values, **more):
        if path.endswith("/usage"):
            raise httpx.ConnectError("no connection")
        return send(method, path, *values, **more)

    worker.gateway.send = broken
    worker.run(once=True)
    assert desk.run(rid)["state"] == "failed"
    totals = spending(desk.client, desk.headers)["totals"]
    assert totals["unreported_attempts"] == 1
    assert len(list((desk.folder / "agent" / "usage").iterdir())) == 1
    # The same worker sends it when it starts again.
    again = desk.worker()
    thread = threading.Thread(target=again.run)
    thread.start()
    desk.wait(
        lambda: not spending(desk.client, desk.headers)["totals"]["unreported_attempts"]
    )
    again.stop("Done")
    thread.join()
    found = spending(desk.client, desk.headers)
    assert found["agents"][0]["input_tokens"] == 7
    assert found["totals"]["unpriced_attempts"] == 1
    assert not list((desk.folder / "agent" / "usage").iterdir())


def test_upgrade_keeps_earlier_usage(desk):
    client, headers, _, worker = desk
    queue(desk)
    worker.finish(
        worker.claim(), extra={"usage": {**USED, "cost_usd": 0.5}}
    ).raise_for_status()
    with server.store.connect() as db:
        db.execute(
            "drop table usage_records,provider_statements,usage_limits; alter table run_artifacts drop column attempt"
        )
        db.execute("update mesh_schema set revision=24")
    server.store.setup(server.store.url)
    found = spending(client, headers)
    assert float(found["totals"]["reported_usd"]) == 0.5
    assert found["agents"][0]["output_tokens"] == 10
    assert schema.VERSION >= 25


def test_price_list_is_checked(monkeypatch):
    for bad in ("[]", '{"m": 1}', '{"m": {"input": -1, "output": 1}}', "x"):
        with pytest.raises(ValueError):
            ledger.parse_prices(bad)
    assert ledger.parse_prices("{}") == {}
