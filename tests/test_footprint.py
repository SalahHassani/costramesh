"""What a task leaves behind, without asking the agent what it did."""

import json

import pytest
from gateway_worker import WORK, connect
from office_team import (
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
from test_agent_runtime import wait_state
from test_gateway import expire
from test_membership import create
from test_tool_runtime import call, grant

import server
from agents import gateway
from missions import footprint


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        yield client, headers, room


def trail(desk, key):
    found = desk[0].get(f"/audit/tasks/{key}", headers=desk[1])
    return found.raise_for_status().json()


def kinds(found):
    return [item["kind"] for item in found["events"]]


def search(desk, **values):
    found = desk[0].get("/audit/events", headers=desk[1], params=values)
    return found.raise_for_status().json()


def test_an_external_task_can_be_reconstructed(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder", WORK)
    worker.register().raise_for_status()
    task(client, headers, "one", aid)
    rid = start(client, headers, "one", allow_provider=True)
    job = worker.claim()
    made = worker.upload(job, "notes.md", b"# Notes").raise_for_status().json()
    worker.finish(job).raise_for_status()
    control(client, headers, rid, "accept").raise_for_status()

    found = trail(desk, "one")
    assert found["outcome"] == "accepted" and found["accepted_by"] == "Owner"
    assert found["retries"] == 0 and found["started"] < found["ended"]
    (run,) = found["runs"]
    assert run["runtime"]["id"] == "fixture"
    assert run["attempts"]["each"][0]["worker"] == worker.instance
    seen = kinds(found)
    order = [
        "task.created",
        "agent.run.ready",
        "agent.run.running",
        "agent.context.provided",
        "agent.artifact.added",
        "agent.run.verifying",
        "agent.run.completed",
    ]
    assert [seen.index(kind) for kind in order] == sorted(map(seen.index, order))
    assert all(
        item["id"] and item["created"] and item["hash"] for item in found["events"]
    )
    given = next(e for e in found["events"] if e["kind"] == "agent.context.provided")
    assert (
        len(given["payload"]["sha256"]) == 64
        and "instructions" in given["payload"]["parts"]
    )
    assert "Prepare" not in json.dumps(given["payload"]), (
        "the text itself is not copied"
    )

    (file,) = found["deliverables"]["files"]
    assert file["task"] == "one" and file["author"] == f"agent:{aid}"
    assert file["accepted"]["by"] == "Owner" and file["previous"] is None
    assert file["sha256"] == made["sha256"]
    history = client.get(f"/audit/files/{made['file']}", headers=headers).json()
    assert history == [file]
    assert client.get("/audit/files/none", headers=headers).status_code == 404


def test_a_lost_worker_and_its_recovery_are_recorded(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder", WORK)
    worker.register().raise_for_status()
    task(client, headers, "one", aid)
    rid = start(client, headers, "one", allow_provider=True)
    worker.claim()
    with server.store.connect() as db:
        db.execute("update gateway_workers set heartbeat=now()-interval '3 minutes'")
    # The background worker may be faster than this test.
    gateway.missed(server.store)
    assert not gateway.missed(server.store), "once is enough"
    expire(rid)
    wait_state(client, headers, rid, "ready")
    found = trail(desk, "one")
    lost = next(e for e in found["events"] if e["kind"] == "agent.worker.disconnected")
    assert lost["payload"]["runs"] == [rid] and lost["source"]["kind"] == "system"
    assert "agent.run.recovery" in kinds(found) and found["retries"] == 1
    worker.beat().raise_for_status()
    worker.beat().raise_for_status()
    assert len(events(client, headers, "agent.worker.returned")) == 1
    job = worker.claim()
    assert job["attempt"] == 2
    problems = search(desk, group="problems", task="one")["events"]
    assert {e["kind"] for e in problems} >= {
        "agent.worker.disconnected",
        "agent.run.recovery",
    }


def test_tools_leave_receipts_with_the_decision(desk, monkeypatch):
    client, headers, _ = desk
    ada = agent(client, headers, "Ada")
    task(client, headers, "notes", ada)
    secret = "ghp_" + "a1B2" * 9
    for tool in ("file.write", "file.read"):
        grant(client, headers, tool, ada).raise_for_status()
    script(
        monkeypatch,
        {
            "Ada": [
                call("web.fetch", url="https://example.org"),
                call("file.write", name="a.md", text=f"token {secret}"),
                call("file.read", name="a.md"),
                submit(),
            ]
        },
    )
    rid = start(client, headers, "notes", connected_tools=["file.write", "file.read"])
    wait_state(client, headers, rid, "waiting_for_tool")
    waiting = trail(desk, "notes")["tools"][0]
    assert waiting["permission"]["decision"] == "waiting"
    control(client, headers, rid, "approve_tool").raise_for_status()
    wait_state(client, headers, rid, "verifying")
    control(client, headers, rid, "accept").raise_for_status()

    found = trail(desk, "notes")
    write, read = found["tools"]
    assert write["permission"] == {
        "needed": "a person",
        "decision": "granted",
        "by": "Owner",
    }
    assert read["permission"]["by"] == "standing grant"
    assert write["seconds"] is not None and write["state"] == "completed"
    assert secret not in json.dumps(found), "a receipt shows no credential"
    refused = next(e for e in found["events"] if e["kind"] == "agent.tool.refused")
    assert refused["payload"]["tool"] == "web.fetch"
    assert refused["source"] == {"kind": "agent", "name": f"agent:{ada}"}
    approved = next(e for e in found["events"] if e["kind"] == "agent.tool.approved")
    assert approved["payload"]["execution"] == write["call"]
    assert approved["source"]["kind"] == "person"
    (file,) = found["deliverables"]["files"]
    assert file["used_by"] == ["notes"] and write["files"] == [file["file"]]


def test_events_can_be_filtered_and_paged(desk):
    client, headers, _ = desk
    ids = {}
    for name in ("Ada", "Ben"):
        ids[name], worker = connect(client, headers, name, WORK)
        worker.register().raise_for_status()
        task(client, headers, name, ids[name])
        start(client, headers, name, allow_provider=True)
        worker.finish(worker.claim()).raise_for_status()
    ada = search(desk, agent=ids["Ada"])["events"]
    assert {e["task"] for e in ada} == {None, "Ada"}
    assert {e["task"] for e in search(desk, task="Ben")["events"]} == {"Ben"}
    first = search(desk, limit=3)
    assert first["more"] and len(first["events"]) == 3
    second = search(desk, limit=3, before=first["events"][-1]["cursor"])
    assert second["events"][0]["cursor"] < first["events"][-1]["cursor"]
    assert client.get("/audit/events?group=x", headers=headers).status_code == 422
    for group in footprint.GROUPS:
        for event in search(desk, group=group)["events"]:
            assert group in event["groups"]


def test_the_timeline_shows_who_did_what_and_when(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder", WORK)
    worker.register().raise_for_status()
    task(client, headers, "one", aid)
    task(client, headers, "two", aid, depends_on=["one"])
    rid = start(client, headers, "one", allow_provider=True)
    worker.finish(worker.claim()).raise_for_status()
    control(client, headers, rid, "accept").raise_for_status()
    found = client.get("/audit/timeline", headers=headers).raise_for_status().json()
    lines = {item["key"]: item for item in found["tasks"]}
    assert lines["two"]["depends_on"] == ["one"] and not lines["two"]["runs"]
    (bar,) = lines["one"]["runs"]
    assert bar["name"] == "Builder" and bar["attempts"][0]["ended"]
    assert "agent.run.decision" in [m["kind"] for m in lines["one"]["moments"]]
    report = client.get("/audit/report", headers=headers).raise_for_status().json()
    assert report["integrity"]["intact"] and len(report["tasks"]) == 2


def test_an_unknown_task_or_project_is_not_found(desk):
    client, headers, _ = desk
    assert client.get("/audit/tasks/none", headers=headers).status_code == 404
    for name in ("x", "0" * 32):
        path = f"/audit/projects/{name}?path=a.py"
        assert client.get(path, headers=headers).status_code == 404
