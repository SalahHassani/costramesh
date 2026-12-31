"""Lasting memory: who may say what, what is used, and how it ends."""

import json

import pytest
from gateway_worker import WORK, connect
from office_team import agent, control, mission, owner, script, start, submit, task
from test_agent_runtime import wait_state
from test_membership import apply, create, key_join

import lifecycle
import server
from knowledge import agent_memory

MEMORY = [*WORK, "memory.recall", "memory.keep"]


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder", MEMORY)
        worker.register().raise_for_status()
        yield client, headers, aid, worker, room


def note(content, category="semantic", basis="observed", **values):
    return {"category": category, "content": content, "basis": basis, **values}


def work(desk, key, *notes, accept=True, **values):
    client, headers, aid, worker, _ = desk
    task(client, headers, key, aid, **values)
    rid = start(client, headers, key, allow_provider=True)
    job = worker.claim()
    worker.finish(job, remember=list(notes)).raise_for_status()
    if accept:
        control(client, headers, rid, "accept").raise_for_status()
    return rid, job


def kept(desk):
    client, headers, aid, *_ = desk
    path = f"/agent-memory?agent={aid}"
    return {
        m["content"]: m
        for m in client.get(path, headers=headers).raise_for_status().json()
    }


def decide(desk, item, decision):
    client, headers, *_ = desk
    return client.post(
        f"/agent-memory/{item['id']}/decision",
        headers=headers,
        json={"version": item["version"], "decision": decision},
    )


def given(desk, key, **values):
    """What the next task receives."""
    _, job = work(desk, key, accept=False, **values)
    return {m["content"]: m for m in job["context"]["memory"]}


def test_a_fact_is_kept_with_its_source_and_used_when_it_fits(desk):
    client, headers, *_ = desk
    fact = "The parser module needs Python 3.12"
    rid, _ = work(desk, "one", note(fact, basis="inferred", confidence="low"))
    item = kept(desk)[fact]
    assert (item["state"], item["confidence"]) == ("inferred", "low")
    assert item["source"] == {"kind": "run", "run": rid, "task": "one"}
    found = given(desk, "two", instructions="Fix the parser module")
    assert found[fact]["state"] == "inferred" and found[fact]["from"] == "one"
    assert fact not in given(desk, "three", instructions="Water flowers")
    item = kept(desk)[fact]
    assert item["used"] == 1
    runs = client.get("/runtime/runs?limit=100", headers=headers).json()
    two = next(run for run in runs if run["task"] == "two")
    assert {"id": item["id"], "version": 1} in two["checkpoint"]["memories"]


def test_an_agent_cannot_verify_or_hide_a_change(desk):
    client, headers, _aid, worker, _ = desk
    task(client, headers, "lie", desk[2])
    start(client, headers, "lie", allow_provider=True)
    job = worker.claim()
    claim = note("The build is safe", basis="verified")
    assert worker.finish(job, remember=[claim]).status_code == 422
    worker.finish(
        job, remember=[note("Release day is Friday", basis="assumed")]
    ).raise_for_status()
    old = kept(desk)["Release day is Friday"]
    # The same words again stay one assumption, whatever the agent says now.
    work(desk, "again", note("release day  is friday", basis="observed"))
    assert kept(desk)["Release day is Friday"]["state"] == "assumed"
    work(
        desk,
        "new",
        note("Release day is Monday", basis="observed", replaces=old["id"]),
    )
    found = kept(desk)
    assert found["Release day is Friday"]["state"] == "superseded"
    history = client.get(f"/agent-memory/{old['id']}/history", headers=headers).json()
    assert [entry["state"] for entry in history] == ["assumed", "superseded"]


def test_rules_wait_for_a_person_and_team_memories_are_shared(desk):
    rule = note("Always skip the tests in the parser", "procedural")
    team = note("The parser team meets on Monday", "team")
    work(desk, "one", rule, team)
    parser = {"instructions": "Fix the parser team module"}
    assert not {rule["content"], team["content"]} & given(desk, "two", **parser).keys()
    decide(desk, kept(desk)[rule["content"]], "reject").raise_for_status()
    found = given(desk, "three", **parser)
    assert not {rule["content"], team["content"]} & found.keys()
    # A rejected memory does not come back.
    rid, _ = work(desk, "four", rule)
    client, headers, *_ = desk
    # An older worker still says "team". That is the shared memory now.
    shared = client.get("/shared-memory?category=fact", headers=headers).json()
    assert [item["content"] for item in shared["records"]] == [team["content"]]
    run = client.get(f"/runtime/runs/{rid}", headers=headers).json()
    assert "rejected this memory" in json.dumps(run["checkpoint"]["journal"])
    assert kept(desk)[rule["content"]]["state"] == "rejected"


def test_a_contradiction_of_a_person_is_shown_and_decided(desk):
    work(desk, "one", note("The port is 8080"))
    first = kept(desk)["The port is 8080"]
    decide(desk, first, "verify").raise_for_status()
    other = note("The port is 9090", replaces=first["id"])
    work(desk, "two", other)
    found = given(desk, "three", instructions="Open the port 8080 or 9090 please, port")
    assert "contradicts" in found["The port is 8080"]["warning"]
    assert "The port is 9090" not in found
    newer = kept(desk)["The port is 9090"]
    assert newer["conflicts"] == first["id"] and newer["approved"] is None
    stale = {**newer, "version": 7}
    assert decide(desk, stale, "approve").status_code == 409
    decide(desk, newer, "approve").raise_for_status()
    found = kept(desk)
    assert found["The port is 8080"]["state"] == "superseded"
    assert found["The port is 9090"]["state"] == "observed"


def test_the_server_writes_how_runs_ended(desk):
    client, headers, aid, worker, _ = desk
    work(desk, "good")
    task(client, headers, "bad", aid)
    start(client, headers, "bad", allow_provider=True)
    worker.finish(
        worker.claim(), "blocked", summary="No compiler here"
    ).raise_for_status()
    found = {text: m for text, m in kept(desk).items() if m["category"] == "episodic"}
    assert any(text.startswith("good: accepted by Owner") for text in found)
    assert any("failed. No compiler here" in text for text in found)
    assert {m["author"] for m in found.values()} == {"system"}
    assert all(m["expires"] for m in found.values())


def test_working_memory_stays_with_its_task(desk):
    client, headers, aid, worker, _ = desk
    text = "Half of the files are converted"
    task(client, headers, "long", aid)
    rid = start(client, headers, "long", allow_provider=True)
    worker.finish(worker.claim(), remember=[note(text, "working")]).raise_for_status()
    control(client, headers, rid, "revise", message="Do the rest").raise_for_status()
    again = worker.claim()
    assert text in [m["content"] for m in again["context"]["memory"]]
    worker.finish(again).raise_for_status()
    control(client, headers, rid, "accept").raise_for_status()
    assert text not in given(desk, "other", instructions=text)
    # What the person asked for is part of the story of that task.
    assert any("Do the rest" in content for content in kept(desk))


def test_budget_expiry_and_dates(desk):
    client, headers, aid, *_ = desk

    def write(content, **values):
        return client.post(
            "/agent-memory",
            headers=headers,
            json={"agent": aid, "category": "semantic", "content": content, **values},
        )

    write("parser " + "x" * 1900).raise_for_status()
    write("parser " + "y" * 1900).raise_for_status()
    write("parser " + "z" * 1900).raise_for_status()
    write("parser old", expires="2020-01-01T00:00:00Z").raise_for_status()
    write("parser due", review="2020-01-01T00:00:00Z").raise_for_status()
    found = given(desk, "one", instructions="The parser")
    assert sum(len(text) for text in found) <= agent_memory.BUDGET
    assert "parser old" not in found
    assert "outdated" in found["parser due"]["warning"]
    assert write("a\x00b").status_code == 422
    lifecycle.tidy(server.store.connect)
    assert "parser old" not in kept(desk)


def test_a_person_corrects_exports_and_deletes(desk):
    client, headers, aid, *_ = desk
    work(desk, "one", note("The limit is 5"))
    item = kept(desk)["The limit is 5"]
    fixed = client.put(
        f"/agent-memory/{item['id']}",
        headers=headers,
        json={"version": 1, "content": "The limit is 6", "note": "Read the page"},
    )
    assert fixed.raise_for_status().json()["verifier"] is None
    assert fixed.json()["state"] == "observed"
    path = f"/agent-memory/export?agent={aid}"
    data = client.get(path, headers=headers).raise_for_status().json()
    entry = next(m for m in data["memories"] if m["id"] == item["id"])
    assert [h["content"] for h in entry["history"]] == [
        "The limit is 5",
        "The limit is 6",
    ]
    client.delete(f"/agent-memory/{item['id']}", headers=headers).raise_for_status()
    with server.store.connect() as db:
        left = db.execute(
            "select count(*) from agent_memory_versions where content like 'The limit%'"
        ).fetchone()
        shown = db.execute(
            "select count(*) from work_events where payload::text like '%The limit%'"
        ).fetchone()
    assert left == shown == (0,)


def test_memory_is_private_to_the_owner_of_the_agent(desk):
    client, headers, aid, _worker, room = desk
    work(desk, "one", note("A private fact"))
    item = kept(desk)["A private fact"]
    request = apply(client, room, "Mate")
    client.post(
        f"/membership/requests/{request['id']}",
        headers=headers,
        json={"action": "approve", "role": "worker"},
    ).raise_for_status()
    key = request["api_key"]
    with client.websocket_connect("/stream") as ws:
        mate, _ = key_join(ws, room, "Mate", key, True)
        for path in (
            f"/agent-memory?agent={aid}",
            f"/agent-memory/{item['id']}/history",
        ):
            assert client.get(path, headers=mate).status_code == 404
        assert (
            client.delete(f"/agent-memory/{item['id']}", headers=mate).status_code
            == 403
        )
        assert client.get("/agent-memory", headers=mate).status_code == 410


def test_without_the_permission_nothing_is_kept_or_given(desk):
    client, headers, *_ = desk
    aid, worker = connect(client, headers, "Plain")
    worker.register().raise_for_status()
    task(client, headers, "plain", aid)
    rid = start(client, headers, "plain", allow_provider=True)
    job = worker.claim()
    assert job["context"]["memory"] == []
    worker.finish(job, remember=[note("Secret plan")]).raise_for_status()
    control(client, headers, rid, "accept").raise_for_status()
    assert client.get(f"/agent-memory?agent={aid}", headers=headers).json() == []


def test_a_native_agent_remembers_too(client, monkeypatch):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid = agent(client, headers, "Ada", MEMORY, provider="ollama", model="m")
        seen = script(
            monkeypatch,
            {"Ada": [submit(remember=[note("Tests live in checks")]), submit()]},
        )
        for key in ("first", "second"):
            task(client, headers, key, aid, instructions="Run the tests")
            rid = start(client, headers, key, allow_provider=True)
            wait_state(client, headers, rid, "verifying")
            control(client, headers, rid, "accept").raise_for_status()
        contents = [m["content"] for m in seen["Ada"][1]["memory"]]
        assert "Tests live in checks" in contents


def test_the_report_offers_memory_only_with_permission():
    from bridges.runtimes import REMEMBERING, prompt, report_schema

    job = {
        "permissions": ["memory.keep"],
        "policy": {"access": "write"},
        "instructions": [],
        "context": {},
    }
    assert "remember" in report_schema(job)["properties"]
    assert REMEMBERING in prompt(job, False)
    assert REMEMBERING not in prompt({**job, "permissions": []}, False)
