"""The server's report of a run: complete, comparable, and not the agent's own account."""

import json
from decimal import Decimal

import pytest
from gateway_worker import connect
from office_team import WORK, control, mission, owner, script, start, submit, task
from test_gateway import expire, wait
from test_membership import create, key_join

from missions import evaluation


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder", [*WORK, "task.review"])
        task(client, headers, "build", aid)
        worker.register().raise_for_status()
        yield client, headers, aid, worker


def report(client, headers, rid):
    path = f"/evaluation/runs/{rid}"
    return client.get(path, headers=headers).raise_for_status().json()


def test_an_accepted_run_has_every_field(desk):
    client, headers, aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    job = worker.claim()
    file = worker.upload(job, "notes.md", b"hello").raise_for_status().json()
    worker.finish(job, extra={"usage": {"model": "m-2026", "cost_usd": 0.25}})
    before = report(client, headers, rid)
    assert before["outcome"] == "waiting for a decision"
    assert not before["decision"]["accepted"]
    control(client, headers, rid, "accept").raise_for_status()
    found = report(client, headers, rid)
    assert (found["schema"], found["version"]) == (evaluation.SCHEMA_NAME, 1)
    assert found["agent"] == {"id": aid, "name": "Builder"}
    assert found["runtime"] == {
        "id": "fixture",
        "version": "1.0",
        "provider": "external",
    }
    assert found["model"]["answered"] == ["m-2026"]
    assert found["mission"]["revision"] == 1 and found["mission"]["id"]
    assert found["task"] == "build"
    assert found["queued"] < found["started"] < found["completed"]
    assert found["attempts"]["count"] == 1
    assert found["deliverables"]["files"] == [file]
    assert found["cost"]["classes"] == ["reported"]
    assert found["cost"]["reported_usd"] == 0.25
    assert found["cost"]["estimated_usd"] is None
    assert found["cost"]["invoiced_usd"] is None
    assert found["decision"]["by"] == "Owner" and found["decision"]["at"]
    assert [item["action"] for item in found["human"]["actions"]] == ["accept"]
    assert found["human"]["interventions"] == 0
    assert found["outcome"] == "accepted"


def test_lost_failed_and_refused_runs_stay_visible(desk):
    client, headers, aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True, max_steps=2)
    worker.claim()
    expire(rid)
    wait(client, headers, rid, "ready")
    found = report(client, headers, rid)
    assert (found["outcome"], found["attempts"]["lost"]) == ("unfinished", 1)
    assert found["cost"]["classes"] == ["unknown"]
    assert found["tokens"]["attempts_without_report"] == 1
    worker.finish(worker.claim(), "blocked", "Cannot do it").raise_for_status()
    assert report(client, headers, rid)["outcome"] == "failed"
    # Success that the agent claims and a person refuses.
    task(client, headers, "second", aid)
    second = start(client, headers, "second", allow_provider=True)
    worker.finish(worker.claim(), summary="Perfect!").raise_for_status()
    control(client, headers, second, "cancel").raise_for_status()
    assert report(client, headers, second)["outcome"] == "rejected"
    # Stopped before there was any result.
    task(client, headers, "third", aid)
    third = start(client, headers, "third", allow_provider=True)
    control(client, headers, third, "cancel").raise_for_status()
    assert report(client, headers, third)["outcome"] == "cancelled"
    listed = client.get("/evaluation/runs", headers=headers).json()["runs"]
    assert {item["run"] for item in listed} == {rid, second, third}
    lines = client.get("/evaluation/compare", headers=headers).json()
    line = next(item for item in lines if item["model"] == "fixture")
    assert line["outcomes"]["failed"] == line["outcomes"]["rejected"] == 1
    assert (line["accepted_share"], line["lost_attempts"]) == (0, 1)


def test_help_of_a_person_is_counted(desk):
    client, headers, _aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    worker.finish(worker.claim(), "question", "Which one?").raise_for_status()
    control(client, headers, rid, "answer", message="The first").raise_for_status()
    worker.finish(worker.claim()).raise_for_status()
    control(client, headers, rid, "revise", message="Shorter").raise_for_status()
    worker.finish(worker.claim()).raise_for_status()
    human = report(client, headers, rid)["human"]
    assert human["interventions"] == 2
    assert [item["action"] for item in human["actions"]] == ["answer", "revise"]


def test_native_and_external_runs_are_compared(desk, monkeypatch):
    client, headers, _aid, worker = desk
    script(monkeypatch, {"Native": [submit("Done")]})
    body = {"name": "Native", "shared": True, "instructions": "I am Native."}
    native = client.post(
        "/agents", headers=headers, json={**body, "permissions": WORK}
    ).json()["id"]
    task(client, headers, "native", native)
    rid = start(client, headers, "native")
    wait(client, headers, rid, "verifying")
    start(client, headers, "build", allow_provider=True)
    worker.finish(worker.claim())
    lines = client.get("/evaluation/compare", headers=headers).json()
    assert [item["runtime"] for item in lines] == ["fixture", "native"]
    assert report(client, headers, rid)["runtime"]["provider"] == "deterministic"


def test_only_a_coordinator_reads_reports(desk):
    client, headers, _aid, worker = desk
    rid = start(client, headers, "build", allow_provider=True)
    key = {"Authorization": "Bearer " + worker.token}
    paths = ("/evaluation/runs", f"/evaluation/runs/{rid}", "/evaluation/compare")
    for path in paths:
        assert client.get(path, headers=key).status_code == 401
    other = create(client, "Other")
    with client.websocket_connect("/stream") as ws:
        foreign, _ = key_join(ws, other, "Other", other["api_key"], True)
        assert client.get(paths[1], headers=foreign).status_code == 404
        assert client.get(paths[0], headers=foreign).json()["runs"] == []


def test_costs_of_different_kinds_are_never_added():
    def run(**cost):
        empty = {"reported_usd": None, "estimated_usd": None}
        return {
            "runtime": {"id": "codex"},
            "model": {"answered": ["x"], "requested": None},
            "outcome": "accepted",
            "attempts": {"count": 1, "lost": 0, "each": [{"elapsed_ms": 1000}]},
            "tokens": {"input_tokens": 1, "output_tokens": 1},
            "cost": {**empty, "attempts_of_unknown_cost": 0, **cost},
            "human": {"interventions": 0},
        }

    rows = [
        run(reported_usd=Decimal(1)),
        run(estimated_usd=Decimal(2)),
        run(attempts_of_unknown_cost=1),
    ]
    (line,) = evaluation.compare(rows)
    assert (line["reported_usd"], line["estimated_usd"]) == (1, 2)
    assert line["attempts_of_unknown_cost"] == 1
    assert "total" not in json.dumps(line, default=str)
