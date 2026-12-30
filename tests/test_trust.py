"""Another member's work runs only in a container, unless the owner names them (M102)."""

from gateway_worker import connect
from office_team import mission, start, task
from test_membership import create, key_join

import server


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
        assert worker.claim()["run"] == rid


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
