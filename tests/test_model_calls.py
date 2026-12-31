"""One logical step can send several requests. Each one is checked and recorded."""

import io
import json
import subprocess
import sys
import threading
import time
import zipfile

import psycopg
import pytest
from gateway_worker import Worker
from office_team import agent, events, mission, owner, spec, start, submit, task
from test_agent_runtime import wait_state
from test_budgets import attempts, desk, queue
from test_membership import create, key_join

import server
from agents import model_adapters
from missions import example
from schema import VERSION

__all__ = ["desk"]  # A fixture of the budget tests.


def answer(calls, outcomes):
    def complete(_provider, model, *_):
        calls.append(model)
        if outcomes.pop(0) == "rejected":
            raise model_adapters.Rejected
        return model_adapters.Completion(json.dumps(submit("Done")), 90, 10)

    return complete


def limit(client, headers, **values):
    client.put("/usage/limits", headers=headers, json=values).raise_for_status()


def run_once(client, headers, key, aid, state, **values):
    task(client, headers, key, aid)
    rid = start(client, headers, key, allow_provider=True, **values)
    wait_state(client, headers, rid, state)
    return client.get(f"/runtime/runs/{rid}", headers=headers).json()


def scene(client, ws, **values):
    headers = owner(ws, create(client))
    mission(client, headers)
    ada = agent(
        client,
        headers,
        "Ada",
        provider="ollama",
        model="first",
        alternative_models=["second"],
        **values,
    )
    return headers, ada


def test_a_request_limit_stops_the_fallback(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        headers, ada = scene(client, ws)
        calls: list = []
        monkeypatch.setattr(model_adapters, "complete", answer(calls, ["rejected"]))
        limit(client, headers, requests=1)
        run_once(client, headers, "one", ada, "failed")
        assert len(calls) == 1
        [record] = attempts(client, headers)
        assert (record["state"], record["requests"]) == ("released", 1)
        assert [call["outcome"] for call in record["calls"]] == ["rejected"]


def test_two_requests_make_two_call_records_and_one_result(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        headers, ada = scene(client, ws)
        calls: list = []
        outcomes = ["rejected", "completed"]
        monkeypatch.setattr(model_adapters, "complete", answer(calls, outcomes))
        limit(client, headers, requests=2)
        run_once(client, headers, "one", ada, "verifying")
        [record] = attempts(client, headers)
        assert (record["requests"], record["used_tokens"]) == (2, 100)
        assert [(c["model"], c["outcome"]) for c in record["calls"]] == [
            (calls[0], "rejected"),
            (calls[1], "completed"),
        ]


def test_an_unpriced_fallback_is_refused(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, create(client))
        mission(client, headers)
        rates = {"input_cost_microunits": 1, "output_cost_microunits": 1}
        ada = agent(
            client,
            headers,
            "Ada",
            provider="openai",
            model="gpt-priced",
            alternative_models=["gpt-unpriced"],
            model_specs={"gpt-priced": rates},
        )
        client.put(
            f"/agents/{ada}/credential",
            headers={**headers, "X-Provider-Key": "synthetic-key"},
        ).raise_for_status()
        monkeypatch.setenv("MESH_MODEL_PRICES", '{"gpt-priced":{"input":1,"output":1}}')
        client.put(
            "/usage/policy", headers=headers, json={"unknown_cost": "refuse"}
        ).raise_for_status()
        calls: list = []
        monkeypatch.setattr(model_adapters, "complete", answer(calls, ["rejected"]))
        run_once(client, headers, "one", ada, "failed")
        assert calls == ["gpt-priced"]


def test_a_held_allowance_resumes_without_anyone(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        headers, ada = scene(client, ws)
        calls: list = []
        monkeypatch.setattr(model_adapters, "complete", answer(calls, ["completed"]))
        with server.store.owner() as db:
            room = db.execute("select id from rooms").fetchone()[0]
            db.execute(
                """insert into usage_records(room,reference,agent,runtime,
                  reserved_tokens,state) values(%s,'held',%s,'native',20000,'held')""",
                (room, ada),
            )
        limit(client, headers, tokens=21000)
        task(client, headers, "one", ada)
        rid = start(client, headers, "one", allow_provider=True)
        run = wait_for(client, headers, rid, lambda r: "budget_wait" in r["checkpoint"])
        assert (run["state"], run["step_count"]) == ("ready", 0)
        assert "reserved" in run["checkpoint"]["budget_wait"]["reason"]
        with server.store.owner() as db:
            db.execute("delete from usage_records where reference='held'")
        wait_for(client, headers, rid, lambda r: r["state"] == "verifying")
        assert len(calls) == 1


def wait_for(client, headers, rid, ready, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = client.get(f"/runtime/runs/{rid}", headers=headers).json()
        if ready(run):
            return run
        time.sleep(0.1)
    raise AssertionError(run)


def test_a_finished_but_unaccepted_input_does_not_unlock(desk):
    client, headers, aid, worker = desk
    task(client, headers, "base", aid)
    task(client, headers, "strict", aid, depends_on=["base"])
    task(client, headers, "early", aid, depends_on=["base"], inputs="provisional")
    with server.store.owner() as db:
        db.execute(
            "update work_tasks set status='completed',result=%s where key='base'",
            ("x" * 2000 + "THE FACT",),
        )
    ready = {
        item["key"]: item["dependencies_satisfied"]
        for item in client.get("/plan/tasks", headers=headers).json()
    }
    assert (ready["strict"], ready["early"]) == (False, True)
    start(client, headers, "early", allow_provider=True)
    [found] = worker.claim()["context"]["dependency_results"]
    assert found["review"] == "provisional" and found["result"].endswith("THE FACT")
    with server.store.owner() as db:
        assert not db.execute(
            "select inputs_accepted(room,key) from work_tasks where key='early'"
        ).fetchone()[0]


@pytest.mark.parametrize("count", [0, 9, 25])
def test_every_input_reaches_the_packet(desk, count):
    client, headers, aid, worker = desk
    keys = [f"in{number:02}" for number in range(count)]
    for key in keys:
        task(client, headers, key)
    task(client, headers, "join", aid, depends_on=keys)
    with server.store.owner() as db:
        db.execute(
            """update work_tasks set status='completed',accepted='Owner',result=%s
            where key<>'join'""",
            ("y" * 2000,),
        )
    start(client, headers, "join", allow_provider=True)
    found = worker.claim()["context"]["dependency_results"]
    assert [item["task"] for item in found] == keys
    assert all(item["truncated"] == (count * 2000 > 30000) for item in found)


def test_losing_an_acceptance_reaches_every_level(desk):
    client, headers, _, _ = desk
    task(client, headers, "a")
    task(client, headers, "b", depends_on=["a"])
    task(client, headers, "c", depends_on=["b"])
    task(client, headers, "other")
    with server.store.owner() as db:
        db.execute("update work_tasks set status='completed',accepted='Owner'")
        db.execute("update work_tasks set accepted=null where key='a'")
        found = dict(db.execute("select key,accepted from work_tasks").fetchall())
    assert found == {"a": None, "b": None, "c": None, "other": "Owner"}


def test_the_migration_adds_the_call_table(client):
    from old_schema import upgrade

    upgrade(server.store, 37)
    with server.store.owner() as db:
        assert db.execute("select revision from mesh_schema").fetchone()[0] == VERSION
        db.execute("select 1 from model_calls")


def a2a_worker(client, desk, headers, aid, slots):
    worker = Worker(client, desk[3].token, runtime="a2a")
    worker.slots = slots
    worker.register().raise_for_status()
    return worker


def test_two_leases_share_one_request_allowance(desk):
    client, headers, aid, _ = desk
    remote = a2a_worker(client, desk, headers, aid, 2)
    limit(client, headers, scope="agent", subject=aid, requests=5)
    queue(desk, "one", "two")
    first = remote.claim()
    assert first["limits"]["requests"] == 5
    assert remote.claim() is None  # Nothing is left to permit.
    remote.on(first, "usage", json={"usage": {"requests": 2}}).raise_for_status()
    second = remote.claim()
    assert second["limits"]["requests"] == 3
    # A lost lease keeps its permit counted until something is reported.
    remote.on(
        second, "stop", json={"key": "stop-second", "reason": "gone", "retry": False}
    ).raise_for_status()
    [mine] = client.get("/usage/spending", headers=headers).json()["limits"]
    assert mine["used_requests"] == 5


def test_a_task_no_worker_can_do_does_not_hide_the_next(desk):
    client, headers, aid, worker = desk
    needs = [{"capability": "run.isolated"}]
    boxed = Worker(client, worker.token, runtime="claude-code")
    boxed.send(
        "POST",
        "register",
        json={
            "instance": boxed.instance,
            "runtime": boxed.runtime,
            "version": "1.0",
            "environment": {"host": "box", "isolation": "container"},
            "capabilities": ["run.isolated"],
            "slots": 1,
        },
    ).raise_for_status()
    for number in range(8):
        task(client, headers, f"special{number}", aid, priority=3, requires=needs)
        answer = client.post(
            "/runtime/runs",
            headers=headers,
            json={
                "key": f"special{number}",
                "task": f"special{number}",
                "allow_provider": True,
                "external": {"isolated": True, "access": "write"},
            },
        )
        assert answer.status_code == 202, answer.text
    queue(desk, "plain")
    assert worker.claim()["task"] == "plain"


def accept(client, headers, revision=1):
    return client.post(
        "/operations/accept", headers=headers, json={"revision": revision}
    )


def finish_all():
    with server.store.owner() as db:
        db.execute(
            "update work_tasks set status='completed',accepted='Owner',result='r'"
        )


def test_an_acceptance_counts_once_and_keeps_its_history(desk):
    client, headers, _, _ = desk
    task(client, headers, "first")
    finish_all()
    one = accept(client, headers).raise_for_status().json()
    again = accept(client, headers).raise_for_status().json()
    assert again["decision"] == one["decision"] and again["at"] == one["at"]
    assert len(events(client, headers, "mission.completed")) == 1
    # A new task reopens it, and Missions and Overview say the same.
    task(client, headers, "second")
    [listed] = client.get("/office/missions", headers=headers).json()
    assert (listed["state"], listed["reopened"]) == ("active", True)
    finish_all()
    two = accept(client, headers).raise_for_status().json()
    assert two["decision"] != one["decision"]
    # A new objective renames the task. The accepted one keeps what it had then.
    mission(client, headers, revision=1, objective="Next", affected=["first"])
    client.put(
        "/plan/tasks",
        headers=headers,
        json=spec("first", title="Renamed", revision=task_revision(client, headers)),
    ).raise_for_status()
    old = client.get("/office/missions/1", headers=headers).json()
    assert old["history"] == "recorded"
    assert {t["key"]: t["title"] for t in old["tasks"]}["first"] != "Renamed"
    assert accept(client, headers).status_code == 409


def task_revision(client, headers, key="first"):
    rows = client.get("/plan/tasks", headers=headers).json()
    return next(row["revision"] for row in rows if row["key"] == key)


@pytest.mark.parametrize("position", [99, 100, 101, 201])
def test_a_waiting_mention_is_found_at_once(client, position):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        with server.store.owner() as db:
            number = db.execute("select id from rooms").fetchone()[0]
            db.execute(
                """insert into assignments(room,name,powers,capabilities,human,role)
                values(%s,'Bo','{}','{}',true,'worker')""",
                (number,),
            )
            for count in range(position):
                body = "@Owner look" if count == position - 1 else f"note {count}"
                db.execute(
                    "insert into messages(room,name,body,nonce) values(%s,'Bo',%s,%s)",
                    (number, body, str(count)),
                )
        found = client.get("/wait/mention?seconds=0", headers=headers).json()
        assert found["text"] == "@Owner look"
        other = client.get(
            "/wait/mention?seconds=0&history=gone", headers=headers
        ).json()
        assert other["type"] == "reset"


def test_an_event_keeps_its_name_when_the_sandbox_id_changes(desk):
    client, headers, _, _ = desk
    before = client.get("/plan/events", headers=headers).json()[0]
    with server.store.owner() as db:
        db.execute("update rooms set invite='rotated'||invite")
        room = db.execute("select id from rooms").fetchone()[0]
        from core import events

        [after] = events.after(db, room, 0, most=1)
    assert after["event_id"] == before["event_id"] and after["id"] != before["id"]


def test_a_reader_of_another_history_starts_again(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        _, joined = key_join(ws, room, "Owner", room["api_key"], True)
    with client.websocket_connect("/stream") as ws:
        ws.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": "Owner",
                "api_key": room["api_key"],
                "human": True,
                "cursor": 5,
                "history": "restored",
            }
        )
        again = ws.receive_json()
        assert again["history"] == joined["history"]
        assert "messages" in again["replay"]


def test_the_overview_costs_the_same_with_one_or_twenty_agents(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, create(client))
        mission(client, headers)
        counted: list = []
        cursor = psycopg.Cursor.execute

        def count(method):
            def run(self, query, *args, **kwargs):
                counted.append((threading.get_ident(), str(query)))
                return method(self, query, *args, **kwargs)

            return run

        def look():
            monkeypatch.setattr(psycopg.Cursor, "execute", count(cursor))
            counted.clear()
            found = client.get("/office/overview", headers=headers).json()
            monkeypatch.setattr(psycopg.Cursor, "execute", cursor)
            # The background worker reads at the same time, on threads of its own.
            [mine] = {thread for thread, query in counted if "with mine as" in query}
            return sum(thread == mine for thread, _ in counted), found

        agent(client, headers, "Agent0")
        one, _ = look()
        for number in range(1, 20):
            agent(client, headers, f"Agent{number}")
        twenty, found = look()
        assert len(found["agents"]) == 20
        assert twenty - one < 10, (one, twenty)


def test_the_first_mission_reaches_an_accepted_result_without_a_model(client):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, create(client))
        shown = client.get("/example", headers=headers).raise_for_status().json()
        assert shown["simulated"] and shown["next"]["action"] == "start"
        assert client.get("/plan/tasks", headers=headers).json() == []
        client.post("/example/start", headers=headers).raise_for_status()
        again = client.post("/example/start", headers=headers).raise_for_status()
        first = again.json()["next"]
        tasks = client.get("/plan/tasks", headers=headers).json()
        assert len(tasks) == 2 and "failed before the change" in tasks[0]["result"]
        steps = []
        step = first
        while step:
            steps.append(step["action"])
            path = (
                f"/plan/tasks/{step['task']}/accept"
                if step["action"] == "accept_task"
                else "/operations/accept"
            )
            client.post(
                path, headers=headers, json={"revision": step["revision"]}
            ).raise_for_status()
            step = client.get("/example", headers=headers).json()["next"]
        assert steps == ["accept_task", "accept_task", "accept_mission"]


def test_the_accepted_package_applies_to_its_base(client, tmp_path):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, create(client))
        assert client.get("/export", headers=headers).status_code == 409
        step = client.post("/example/start", headers=headers).json()["next"]
        while step:
            path = (
                f"/plan/tasks/{step['task']}/accept"
                if step["action"] == "accept_task"
                else "/operations/accept"
            )
            client.post(path, headers=headers, json={"revision": step["revision"]})
            step = client.get("/example", headers=headers).json()["next"]
        first = client.get("/export/package", headers=headers).raise_for_status()
        assert client.get("/export/package", headers=headers).content == first.content
        package, base = tmp_path / "package", tmp_path / "base"
        zipfile.ZipFile(io.BytesIO(first.content)).extractall(package)
        base.mkdir()
        (base / "ticket.py").write_text(example.BUG)
        (base / "test_ticket.py").write_text(example.TEST)

        def run(*args, cwd):
            return subprocess.run(
                [sys.executable, *args], cwd=cwd, capture_output=True, check=False
            )

        assert run(package / "verify.py", base, cwd=tmp_path).returncode == 0
        assert run("-m", "unittest", "test_ticket", cwd=base).returncode == 0
        # A base that moved on is noticed.
        (base / "ticket.py").write_text("changed")
        assert run(package / "verify.py", base, cwd=tmp_path).returncode != 0
