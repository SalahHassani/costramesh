"""Cases that an independent check of M71 to M80 added."""

import threading

from gateway_worker import Worker
from office_team import agent, control, events, mission, spec, start, task
from test_budgets import desk, queue
from test_membership import create, key_join
from test_model_calls import accept, answer, finish_all, limit, wait_for

import server
from agents import model_adapters

__all__ = ["desk"]


def a2a(desk):
    client, _, _, known = desk
    worker = Worker(client, known.token, runtime="a2a")
    worker.register().raise_for_status()
    return worker


def test_a_native_run_waits_for_requests_that_a_worker_holds(desk, monkeypatch):
    client, headers, _, _ = desk
    monkeypatch.setattr(model_adapters, "complete", answer([], ["completed"]))
    worker = a2a(desk)
    # So few that the first start needs them all. More would be shared.
    limit(client, headers, requests=3)
    queue(desk, "remote")
    job = worker.claim()
    assert job["limits"]["requests"] == 3
    ada = agent(client, headers, "Ada", provider="ollama", model="first")
    task(client, headers, "native", ada)
    rid = start(client, headers, "native", allow_provider=True)
    run = wait_for(
        client,
        headers,
        rid,
        lambda r: r["state"] != "ready" or "budget_wait" in r["checkpoint"],
    )
    assert (run["state"], run["step_count"]) == ("ready", 0)
    worker.on(job, "usage", json={"usage": {"requests": 2}}).raise_for_status()
    wait_for(client, headers, rid, lambda r: r["state"] == "verifying")


def test_a_model_step_holds_only_its_own_time(desk, monkeypatch):
    client, headers, _, _ = desk
    monkeypatch.setattr(model_adapters, "complete", answer([], ["completed"]))
    limit(client, headers, seconds=3600)
    ada = agent(client, headers, "Ada", provider="ollama", model="first")
    task(client, headers, "native", ada)
    rid = start(client, headers, "native", allow_provider=True)
    wait_for(client, headers, rid, lambda r: r["state"] == "verifying")
    [record] = client.get("/usage/attempts", headers=headers).json()
    assert record["most_seconds"] == 150


def test_two_approvers_at_once_make_one_decision(desk):
    client, headers, _, _ = desk
    task(client, headers, "first")
    finish_all()
    found: list = []
    threads = [
        threading.Thread(target=lambda: found.append(accept(client, headers).json()))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({item["decision"] for item in found}) == 1
    assert len(events(client, headers, "mission.completed")) == 1


def test_an_acceptance_from_before_the_records_keeps_its_time(desk):
    client, headers, _, _ = desk
    task(client, headers, "first")
    finish_all()
    first = accept(client, headers).raise_for_status().json()
    with server.store.connect() as db:
        db.execute("delete from mission_acceptances")
    again = accept(client, headers).raise_for_status().json()
    assert (again["by"], again["decision"]) == (first["by"], None)
    assert again["at"] is not None
    assert len(events(client, headers, "mission.completed")) == 1


def test_a_reused_task_keeps_the_earlier_files(desk):
    client, headers, aid, worker = desk

    def work(content, revision):
        client.put(
            "/plan/tasks",
            headers=headers,
            json=spec("report", assignee=aid, title=content, revision=revision),
        ).raise_for_status()
        body = {"key": content, "task": "report", "allow_provider": True}
        client.post("/runtime/runs", headers=headers, json=body).raise_for_status()
        job = worker.claim()
        worker.upload(job, "report.txt", content.encode()).raise_for_status()
        worker.finish(job).raise_for_status()
        control(client, headers, job["run"], "accept").raise_for_status()

    work("old", 0)
    accept(client, headers).raise_for_status()
    before = client.get("/office/missions/1", headers=headers).json()
    mission(client, headers, revision=1, objective="Next", affected=["report"])
    rows = client.get("/plan/tasks", headers=headers).json()
    work("new", rows[0]["revision"])
    after = client.get("/office/missions/1", headers=headers).json()
    assert len(before["files"]) == 1
    assert [(f["file"], f["version"]) for f in after["files"]] == [
        (f["file"], f["version"]) for f in before["files"]
    ]
    assert after["tasks"][0]["title"] == "old"


def test_files_named_only_in_the_result_are_listed(client):
    # The built-in example hands in files without an agent run.
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        mine = key_join(ws, room, "Owner", room["api_key"], True)[0]
        step = client.post("/example/start", headers=mine).json()["next"]
        while step:
            path = (
                f"/plan/tasks/{step['task']}/accept"
                if step["action"] == "accept_task"
                else "/operations/accept"
            )
            client.post(path, headers=mine, json={"revision": step["revision"]})
            step = client.get("/example", headers=mine).json()["next"]
        found = client.get("/office/missions/1", headers=mine).json()["files"]
        assert len(found) == 3 and all(file["name"] for file in found)


def test_an_event_reader_learns_of_a_restore(desk):
    client, headers, _, _ = desk
    task(client, headers, "first")
    known = client.get("/events", headers=headers).json()
    query = {"after": known["cursor"], "history": known["history"]}
    assert not client.get("/events", headers=headers, params=query).json()["reset"]
    with server.store.connect() as db:
        db.execute("update mesh_history set epoch=gen_random_uuid()")
    task(client, headers, "second")
    again = client.get("/events", headers=headers, params=query).json()
    assert again["reset"] and len(again["events"]) > 1
