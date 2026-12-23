"""Independent requests in one sandbox do not wait for each other, and stay consistent."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager

import psycopg
import pytest
from gateway_worker import archive, connect
from office_team import mission, owner, start, task
from starlette.websockets import WebSocketDisconnect
from test_membership import create

import server

SOON = 5


@pytest.fixture
def desk(client):
    room = client.room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        project = client.post(
            "/projects?name=App", headers=headers, content=archive(app_py="print(1)\n")
        ).json()["id"]
        aid, worker = connect(client, headers, "Builder")
        task(client, headers, "build", aid)
        body = {"task": "build", "agent": aid, "profile": "python"}
        client.post(
            f"/projects/{project}/workspaces", headers=headers, json=body
        ).raise_for_status()
        start(client, headers, "build", allow_provider=True)
        worker.register().raise_for_status()
        yield client, headers, worker, worker.claim(), ws


@contextmanager
def busy():
    """Another change holds the sandbox."""
    with server.store.connect() as db:
        db.execute("select 1 from rooms for update")
        yield db


def soon(pool, call, *values):
    return pool.submit(call, *values).result(SOON)


def test_reads_and_heartbeats_do_not_wait_for_a_change(desk):
    client, headers, worker, job, _ = desk
    file = worker.upload(job, "note.txt", b"note").json()
    paths = (
        "/plan/tasks",
        "/plan/events",
        "/messages",
        "/files",
        "/usage",
        "/analytics",
        "/gateway",
        "/operations/state",
        "/projects/workspaces",
        "/runtime/runs",
        "/runtime/progress",
        "/runtime/tasks/build/candidates",
        "/wait/task?seconds=0",
    )
    with ThreadPoolExecutor(4) as pool:
        with busy():
            for path in paths:
                reply = soon(pool, lambda path=path: client.get(path, headers=headers))
                assert reply.status_code == 200, path
            assert soon(pool, worker.beat, job).json()["runs"][0]["continue"]
            assert soon(pool, worker.claim) is None
            for name in ("workspace", "inputs"):
                assert soon(pool, worker.on, job, name, "GET").status_code == 200
            probe = soon(pool, lambda: worker.on(job, "progress", json={}))
            assert probe.json() == {"recorded": True}
        path = f"/files/{file['file']}/1"
        assert client.get(path, headers=headers).content == b"note"
    with server.store.connect() as db:
        assert db.execute(
            "select count(*) from audit where action='resource.read'"
        ).fetchone() == (1,)


def test_an_open_page_polls_without_the_lock(desk):
    client, headers, _, _, _ = desk
    with busy() as db:
        room = db.execute("select id from rooms").fetchone()[0]
        session = server.Join(
            sandbox_id=server.session(headers["Authorization"]).sandbox_id,
            name="Owner",
            human=True,
            api_key=client.room["api_key"],
        )
        started = time.monotonic()
        result = server.exchange(session, 0)
        assert result[2][0] == "Owner" and time.monotonic() - started < SOON
        assert room


def test_a_read_cannot_change_anything(desk):
    _, headers, _, _, _ = desk
    with (
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
        server.access(headers["Authorization"], "read") as (db, room, name),
    ):
        server.audit.write(db, room, name, "read")


def test_a_heartbeat_waits_for_a_change_to_its_own_run(desk):
    """The change takes the lease first and the run second, the opposite order."""
    _, _, worker, job, _ = desk
    with ThreadPoolExecutor(2) as pool:
        with busy() as db:
            db.execute("update work_leases set expires=expires")
            beat = pool.submit(worker.beat, job)
            time.sleep(0.5)
            assert not beat.done()
            db.execute("update agent_runs set fence=null,state='ready',deadline=null")
        answer = beat.result(SOON).json()["runs"][0]
    assert answer == {
        "run": job["run"],
        "continue": False,
        "reason": "This run lease is no longer active.",
    }


def test_a_heartbeat_sees_a_revocation_that_was_in_progress(desk):
    client, headers, worker, job, _ = desk
    with ThreadPoolExecutor(2) as pool:
        with busy() as db:
            room, agent = db.execute(
                "select room,agent from gateway_credentials"
            ).fetchone()
            server.gateway.revoke(db, room, agent)
            beat = pool.submit(worker.beat, job)
            time.sleep(0.3)
        assert beat.result(SOON).status_code == 401
    run = client.get(f"/runtime/runs/{job['run']}", headers=headers).json()
    assert run["state"] == "ready"
    for reply in (
        worker.on(job, "workspace", "GET"),
        worker.on(job, "progress", json={}),
        worker.upload(job, "late.txt", b"late"),
    ):
        assert reply.status_code == 401


def test_a_stopped_mission_still_ends_a_run_through_its_heartbeat(desk):
    client, headers, worker, job, _ = desk
    client.put(
        "/operations/stop", headers=headers, json={"halted": True}
    ).raise_for_status()
    answer = worker.beat(job).json()["runs"][0]
    assert (answer["continue"], answer["reason"]) == (False, "The mission was stopped.")


def test_readers_never_skip_an_event(desk):
    """A cursor that a reader has passed cannot appear later."""
    client, headers, worker, job, _ = desk
    done = threading.Event()
    seen: list[int] = []

    def follow():
        after = 0
        while True:
            last = done.is_set()
            rows = client.get(f"/plan/events?after={after}", headers=headers).json()
            seen.extend(row["cursor"] for row in rows)
            after = seen[-1] if seen else 0
            if last and not rows:
                return

    reader = threading.Thread(target=follow)
    reader.start()
    with ThreadPoolExecutor(6) as pool:
        replies = list(
            pool.map(
                lambda n: worker.on(job, "progress", json={"note": f"Step {n}"}),
                range(60),
            )
        )
    done.set()
    reader.join(30)
    assert all(reply.is_success for reply in replies)
    with server.store.connect() as db:
        stored = [
            row[0]
            for row in db.execute("select cursor from work_events order by cursor")
        ]
    assert seen == stored


def test_open_pages_share_connections_and_still_hear_everything(desk):
    """Pages that wait hold no database connection. News and revocation reach them."""
    client, headers, worker, job, _ = desk
    room = server.session(headers["Authorization"])
    joining = {"sandbox_id": room.sandbox_id, "name": "Owner", "human": True}
    joining |= {"capabilities": ["mission-events"], "work_cursor": 0}
    joining["api_key"] = client.room["api_key"]

    def connections():
        with server.store.connect() as db:
            return db.execute(
                "select count(*) from pg_stat_activity where datname=current_database()"
            ).fetchone()[0]

    before = connections()
    with ExitStack() as stack:
        pages = []
        for _ in range(40):
            page = stack.enter_context(client.websocket_connect("/stream"))
            page.send_json(joining)
            assert page.receive_json()["type"] == "joined"
            pages.append(page)
        # The cache of idle readers holds sixteen at most.
        assert connections() <= before + 16 + 8
        worker.on(job, "progress", json={"note": "Heard?"}).raise_for_status()
        started = time.monotonic()
        for page in pages:
            seen = False
            while not seen:
                packet = page.receive_json()
                seen = "Heard?" in str(packet)
        assert time.monotonic() - started < SOON
        with server.store.connect() as db:
            db.execute("update rooms set expires=now()")
        with pytest.raises(WebSocketDisconnect):
            pages[0].receive_json()
