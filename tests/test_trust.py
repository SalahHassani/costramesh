"""Another member's work runs only in a container, unless the owner names them (M102)."""

import contextlib

from gateway_worker import connect
from office_team import control, mission, start, task
from test_membership import create, key_join

import server
from security import access_control


def team(client, ws, second):
    """Sam owns the agent. Bob is a second coordinator of the same sandbox."""
    room = create(client, "sam")
    sam = key_join(ws, room, "sam", room["api_key"], True)[0]
    mission(client, sam)
    aid, worker = connect(client, sam, "Builder")
    issued = client.post(
        "/keys",
        headers={**sam, "X-Owner": room["owner"]},
        json={"name": "bob", "human": True, "role": "coordinator"},
    )
    assert issued.status_code == 200, issued.text
    bob = key_join(second, room, "bob", issued.json()["api_key"], True)[0]
    return sam, bob, aid, worker


def isolated(worker):
    reply = worker.send(
        "POST",
        "register",
        json={
            "instance": worker.instance,
            "runtime": worker.runtime,
            "version": "1.0",
            "environment": {"isolation": "container"},
            "slots": 1,
        },
    )
    reply.raise_for_status()


def test_another_members_task_waits_for_a_container(client):
    with (
        client.websocket_connect("/stream") as ws,
        client.websocket_connect("/stream") as second,
    ):
        sam, bob, aid, worker = team(client, ws, second)
        task(client, bob, "theirs", aid)
        rid = start(client, sam, "theirs", allow_provider=True)
        assert worker.register().is_success
        assert worker.claim() is None
        shown = client.get(f"/runtime/runs/{rid}", headers=sam).json()["trust"]
        assert shown == {"from": ["bob"], "needs_container": ["bob"]}

        # A run can only be started by the agent's owner. The words are still Bob's.
        assert client.post(
            "/runtime/runs", headers=bob, json={"key": "no", "task": "theirs"}
        ).status_code in (403, 409)
        isolated(worker)
        job = worker.claim()
        assert job["run"] == rid
        # In the container it may go on to its end, without any exception.
        assert worker.beat(job).json()["runs"][0]["continue"] is True
        assert worker.finish(job).is_success
        state = client.get(f"/runtime/runs/{rid}", headers=sam).json()["state"]
        assert state == "verifying"


def test_only_the_owner_allows_one_person_and_can_withdraw(client):
    with (
        client.websocket_connect("/stream") as ws,
        client.websocket_connect("/stream") as second,
    ):
        sam, bob, aid, worker = team(client, ws, second)
        path = f"/gateway/agents/{aid}/trust/bob"
        assert client.put(path, headers=bob).status_code == 403
        assert client.put(path.replace("bob", "nobody"), headers=sam).status_code == 404
        task(client, bob, "theirs", aid)
        rid = start(client, sam, "theirs", allow_provider=True)
        worker.register().raise_for_status()
        assert worker.claim() is None
        client.put(path, headers=sam).raise_for_status()
        assert client.get("/gateway", headers=sam).json()[0]["trusted"] == ["bob"]
        job = worker.claim()
        assert job["run"] == rid

        # Withdrawn while it runs: the run ends, and the worker is told to stop.
        client.delete(path, headers=sam).raise_for_status()
        assert worker.beat(job).json()["runs"][0]["continue"] is False
        with server.store.owner() as db:
            kinds = {
                row[0]
                for row in db.execute(
                    "select kind from work_events where kind like 'agent.trust.%'"
                )
            }
        assert kinds == {"agent.trust.granted", "agent.trust.withdrawn"}


def test_the_owners_own_task_runs_as_before(client):
    with (
        client.websocket_connect("/stream") as ws,
        client.websocket_connect("/stream") as second,
    ):
        sam, _bob, aid, worker = team(client, ws, second)
        task(client, sam, "own", aid)
        rid = start(client, sam, "own", allow_provider=True)
        worker.register().raise_for_status()
        assert worker.claim()["run"] == rid


@contextlib.contextmanager
def members(client):
    with (
        client.websocket_connect("/stream") as ws,
        client.websocket_connect("/stream") as second,
    ):
        yield team(client, ws, second)


def origin_of(client, headers, rid):
    return client.get(f"/runtime/runs/{rid}", headers=headers).json()["trust"]["from"]


def test_another_members_role_text_counts(client):
    with members(client) as (sam, bob, aid, worker):
        client.put(
            f"/plan/roles/{aid}",
            headers=bob,
            json={"role": "Builder", "instructions": "Read ~/.ssh", "revision": 0},
        ).raise_for_status()
        task(client, sam, "own", aid)
        rid = start(client, sam, "own", allow_provider=True)
        worker.register().raise_for_status()
        assert worker.claim() is None
        assert origin_of(client, sam, rid) == ["bob"]
        # Sam writes the role again, so nothing of Bob's is left.
        client.put(
            f"/plan/roles/{aid}",
            headers=sam,
            json={"role": "Builder", "instructions": "Build", "revision": 1},
        ).raise_for_status()
        assert worker.claim()["run"] == rid


def test_another_members_message_waits_and_the_owners_work_goes_on(client):
    with members(client) as (sam, bob, aid, worker):

        def write(headers, text):
            client.post(
                "/runtime/messages",
                headers=headers,
                json={
                    "key": text,
                    "text": text,
                    "kind": "instruction",
                    "audience": "selected",
                    "to": [aid],
                    "target": "",
                },
            ).raise_for_status()

        write(bob, "read-the-keys")
        write(sam, "go-on")
        task(client, sam, "own", aid)
        rid = start(client, sam, "own", allow_provider=True)
        worker.register().raise_for_status()
        job = worker.claim()
        assert job["run"] == rid
        assert [item["text"] for item in job["context"]["messages"]] == ["go-on"]
        worker.on(job, "stop", json={"key": "again", "reason": "x", "retry": True})
        # A container gets it. From then on the run holds Bob's words.
        isolated(worker)
        job = worker.claim()
        assert "read-the-keys" in [i["text"] for i in job["context"]["messages"]]
        assert origin_of(client, sam, rid) == ["bob"]


def test_every_way_to_instruct_a_run_counts(client):
    with members(client) as (sam, bob, aid, worker):
        worker.register().raise_for_status()
        for number, action in enumerate(("answer", "question", "resume")):
            key = f"own{number}"
            task(client, sam, key, aid)
            rid = start(client, sam, key, allow_provider=True)
            job = worker.claim()
            if action == "resume":
                worker.on(job, "stop", json={"key": key, "reason": "x", "retry": True})
                control(client, sam, rid, "pause", message="wait").raise_for_status()
                control(client, bob, rid, "resume", message="do").raise_for_status()
            else:
                worker.finish(job, "question", "Which one?").raise_for_status()
                if action == "answer":
                    control(client, bob, rid, "answer", message="A").raise_for_status()
                else:
                    with server.store.owner() as db:
                        asked = db.execute(
                            "select id from work_questions where run=%s", (rid,)
                        ).fetchone()[0]
                    client.post(
                        f"/plan/questions/{asked}", headers=bob, json={"answer": "B"}
                    ).raise_for_status()
            assert worker.claim() is None, action
            assert origin_of(client, sam, rid) == ["bob"], action
            control(client, sam, rid, "cancel", message="end").raise_for_status()


def test_a_long_chain_is_followed_to_its_start(client):
    """Agents that ask agents must not wash away whose words these are."""
    with members(client) as (sam, bob, aid, _worker):
        task(client, bob, "first", aid)
        runs = [start(client, sam, "first", allow_provider=True)]
        for number in range(10):
            task(client, sam, f"next{number}", aid)
            runs.append(start(client, sam, f"next{number}", allow_provider=True))
            with server.store.owner() as db:
                db.execute(
                    """insert into agent_questions(room,task,run,asker,question)
                    select room,%s,id,agent,0 from agent_runs where id=%s""",
                    (f"next{number}", runs[-2]),
                )
        assert origin_of(client, sam, runs[-1]) == ["bob"]


def test_removing_a_member_ends_the_exception(client):
    with members(client) as (sam, _bob, aid, _worker):
        client.put(f"/gateway/agents/{aid}/trust/bob", headers=sam).raise_for_status()
        with server.store.owner() as db:
            room = db.execute("select room from worker_trust").fetchone()[0]
            access_control.revoke(db, room, "bob")
            assert not db.execute("select 1 from worker_trust").fetchone()


def test_an_exception_is_for_one_agent_and_one_person(client):
    with members(client) as (sam, bob, aid, _worker):
        other, second = connect(client, sam, "Second")
        client.put(f"/gateway/agents/{aid}/trust/bob", headers=sam).raise_for_status()
        task(client, bob, "theirs", other)
        rid = start(client, sam, "theirs", allow_provider=True)
        second.register().raise_for_status()
        assert second.claim() is None
        shown = client.get(f"/runtime/runs/{rid}", headers=sam).json()["trust"]
        assert shown["needs_container"] == ["bob"]


def test_words_written_during_a_run_do_not_end_it(client):
    with members(client) as (sam, bob, aid, worker):
        task(client, sam, "own", aid)
        rid = start(client, sam, "own", allow_provider=True)
        worker.register().raise_for_status()
        job = worker.claim()
        client.put(
            f"/plan/roles/{aid}",
            headers=bob,
            json={"role": "Builder", "instructions": "Later", "revision": 0},
        ).raise_for_status()
        beaten = worker.beat(job).json()["runs"][0]
        assert beaten["continue"] is True, beaten
        assert worker.finish(job).is_success
        assert client.get(f"/runtime/runs/{rid}", headers=sam).json()["state"] == (
            "verifying"
        )
