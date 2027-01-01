"""The capability contract: what is claimed, possible, allowed, available and proven."""

import pytest
from gateway_worker import WORK, Worker, connect, credential
from office_team import agent, control, events, mission, owner, start, task
from test_membership import apply, create

import server
from agents import capabilities


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        yield client, headers, room


def levels(client, headers, aid):
    found = client.get(f"/agents/{aid}/capabilities", headers=headers)
    return {c["id"]: c for c in found.raise_for_status().json()["capabilities"]}


def join(worker, *features, version="1.0"):
    return worker.send(
        "POST",
        "register",
        json={
            "instance": worker.instance,
            "runtime": worker.runtime,
            "version": version,
            "capabilities": list(features),
        },
    ).raise_for_status()


def needs(*names, verified=False):
    return [{"capability": name, "verified": verified} for name in names]


def run(client, headers, name, **values):
    return client.post(
        "/runtime/runs",
        headers=headers,
        json={"key": name, "task": name, "allow_provider": True, **values},
    )


def accepted(client, headers, worker, name, **values):
    rid = start(client, headers, name, allow_provider=True, **values)
    job = worker.claim()
    worker.finish(job).raise_for_status()
    control(client, headers, rid, "accept").raise_for_status()
    return rid


def test_the_five_levels_are_separate(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder", capabilities=["Python"])
    found = levels(client, headers, aid)
    # Nobody has connected, so the claim stands alone.
    assert found["skill:python"]["declared"] and not found["skill:python"]["available"]
    assert found["commands.run"]["runtime"] is None
    assert not found["task.review"]["granted"]
    join(worker, "commands.run", "made.up")
    found = levels(client, headers, aid)
    run_commands = found["commands.run"]
    assert run_commands["runtime"] and run_commands["available"]
    assert run_commands["verified"] == {"state": "unverified"}
    assert found["run.isolated"]["runtime"] is False
    # A worker can announce an ability. It cannot give itself a right.
    join(worker, "task.review", "task.plan", "commands.run")
    found = levels(client, headers, aid)
    assert not found["task.review"]["granted"] and not found["task.plan"]["runtime"]
    assert "made.up" not in found
    client.put(
        f"/gateway/agents/{aid}/pause", headers=headers, json={"paused": True}
    ).raise_for_status()
    found = levels(client, headers, aid)
    assert found["commands.run"]["granted"] and not found["commands.run"]["available"]


def test_native_abilities_follow_granted_tools(desk):
    client, headers, _ = desk
    aid = agent(client, headers, "Writer", WORK)
    assert not levels(client, headers, aid)["files.read"]["granted"]
    tool = next(
        t
        for t in client.get("/tools/registry", headers=headers).json()["tools"]
        if t["id"] == "file.read"
    )
    path = "/tools/registry/file.read/grants"
    client.put(
        path, headers=headers, json={"agent": aid, "version": tool["version"]}
    ).raise_for_status()
    found = levels(client, headers, aid)
    assert found["files.read"]["available"] and found["tool:file.read"]["available"]
    assert found["run.isolated"]["runtime"] is False
    task(client, headers, "read", aid, requires=needs("files.read"))
    refused = run(client, headers, "read")
    assert refused.status_code == 409 and "does not allow" in refused.text
    run(client, headers, "read", connected_tools=["file.read"]).raise_for_status()
    client.delete(path + "/" + aid, headers=headers).raise_for_status()
    assert not levels(client, headers, aid)["files.read"]["granted"]


def test_a_task_names_what_it_needs(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder")
    task(client, headers, "test", aid, requires=needs("commands.run"))
    refused = run(client, headers, "test")
    assert refused.status_code == 409 and "no connected worker" in refused.text
    join(worker)
    assert run(client, headers, "test").status_code == 409
    join(worker, "commands.run")
    refused = run(client, headers, "test")
    assert refused.status_code == 409 and "does not allow" in refused.text
    run(client, headers, "test", external={"commands": True}).raise_for_status()
    # The other worker of this agent cannot run commands, so it leaves the run alone.
    other = Worker(client, credential(client, headers, aid)["token"])
    join(other, "session.resume")
    assert other.claim() is None
    assert worker.claim()["task"] == "test"
    bad = client.put(
        "/plan/tasks",
        headers=headers,
        json={
            "key": "bad",
            "title": "x",
            "instructions": "x",
            "criteria": "x",
            "requires": needs("fly"),
        },
    )
    assert bad.status_code == 422 and "Unknown capability" in bad.text


def test_only_accepted_work_or_a_person_verifies(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder", capabilities=["python"])
    join(worker)
    task(client, headers, "sure", aid, requires=needs("skill:python", verified=True))
    refused = run(client, headers, "sure")
    assert refused.status_code == 409 and "not verified" in refused.text
    task(client, headers, "first", aid, capabilities=["python"])
    rid = start(client, headers, "first", allow_provider=True)
    worker.finish(worker.claim()).raise_for_status()
    # A submitted result proves nothing yet.
    state = levels(client, headers, aid)["skill:python"]["verified"]["state"]
    assert state == "unverified"
    control(client, headers, rid, "accept").raise_for_status()
    proof = levels(client, headers, aid)["skill:python"]["verified"]
    assert (proof["state"], proof["how"], proof["run"]) == (
        "verified",
        "accepted work",
        rid,
    )
    candidates = "/runtime/tasks/sure/candidates"
    assert client.get(candidates, headers=headers).json()
    # Another version of the program has proven nothing.
    join(worker, version="2.0")
    proof = levels(client, headers, aid)["skill:python"]["verified"]
    assert proof["state"] == "expired" and "changed" in proof["reason"]
    assert not client.get(candidates, headers=headers).json()


def test_a_person_can_confirm_and_deny(desk):
    client, headers, room = desk
    aid, worker = connect(client, headers, "Builder")
    path = f"/agents/{aid}/capabilities/commands.run/proofs"
    seen = {"works": True, "note": "Ran the tests of our project"}
    assert client.post(path, headers=headers, json=seen).status_code == 409
    join(worker, "commands.run")
    client.post(path, headers=headers, json=seen).raise_for_status()
    assert levels(client, headers, aid)["commands.run"]["verified"]["by"] == "Owner"
    client.post(
        path, headers=headers, json={"works": False, "note": "Hangs"}
    ).raise_for_status()
    found = levels(client, headers, aid)["commands.run"]
    assert found["verified"]["state"] == "failed" and not found["available"]
    task(client, headers, "test", aid, requires=needs("commands.run"))
    refused = run(client, headers, "test", external={"commands": True})
    assert refused.status_code == 409 and "does not work" in refused.text
    assert events(client, headers, "agent.capability.failed")
    with server.store.connect() as db:
        db.execute(
            "update capability_proofs set works=true,created=created-interval '91 days'"
        )
    proof = levels(client, headers, aid)["commands.run"]["verified"]
    assert proof["state"] == "expired" and "old" in proof["reason"]
    unknown = f"/agents/{aid}/capabilities/fly/proofs"
    assert client.post(unknown, headers=headers, json=seen).status_code == 422
    foreign = {**seen, "run": "00000000-0000-0000-0000-000000000001"}
    assert client.post(path, headers=headers, json=foreign).status_code == 422
    request = apply(client, room, "Watcher")
    client.post(
        f"/membership/requests/{request['id']}",
        headers=headers,
        json={"decision": "approve", "role": "observer"},
    )
    assert client.post(path, json=seen).status_code in (401, 422)


def test_delegation_checks_the_needs_too(desk):
    client, headers, _ = desk
    lead, chief = connect(client, headers, "Lead", [*WORK, "task.delegate"])
    join(chief)
    helper, hands = connect(client, headers, "Helper")
    join(hands, "session.resume")
    task(client, headers, "whole", lead)
    rid = start(client, headers, "whole", allow_provider=True)
    job = chief.claim()
    part = {
        "key": "part",
        "title": "Part",
        "instructions": "Run it",
        "criteria": "Ran",
        "assignee": helper,
        "requires": needs("commands.run"),
    }
    chief.finish(job, "delegate", delegation={"tasks": [part]}).raise_for_status()
    journal = client.get(f"/runtime/runs/{rid}", headers=headers).json()["checkpoint"]
    assert "Run commands: its program cannot do this" in str(journal["journal"])
    assert all(
        row["key"] != "part"
        for row in client.get("/plan/tasks", headers=headers).json()
    )


def test_the_catalog_describes_every_capability(desk):
    client, headers, _ = desk
    found = client.get("/capabilities", headers=headers).raise_for_status().json()
    assert found["version"] == capabilities.VERSION
    assert {c["id"] for c in found["capabilities"]} == set(capabilities.CATALOG)
    assert all(c["promises"] and c["limits"] for c in found["capabilities"])


def test_the_real_worker_announces_only_what_it_was_started_with():
    from types import SimpleNamespace

    from bridges.runtimes import ClaudeCode, Codex
    from bridges.worker import Worker as Real

    def features(runtime, commands=False, container=None):
        return set(
            Real.features(
                SimpleNamespace(  # type: ignore[arg-type]
                    runtime=runtime,
                    container=container,
                    pulls=None,
                    repository=None,
                    options=SimpleNamespace(commands=commands),
                )
            )
        )

    assert "commands.run" not in features(ClaudeCode)
    assert "commands.run" in features(ClaudeCode, commands=True)
    assert {"commands.run", "run.isolated"} <= features(ClaudeCode, container=object())
    assert "commands.run" in features(Codex) and "usage.cost" not in features(Codex)
    assert features(ClaudeCode, True, object()) <= set(capabilities.CATALOG)
