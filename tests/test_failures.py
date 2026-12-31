"""Lost connections, crashes and doubles. Whatever fails, one valid worker finishes a
task once, and the sandbox can say afterwards what happened."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from gateway_worker import Worker, connect, credential
from office_team import WORK, control, events, mission, owner, recovered, start
from test_external_reliability import desk as desk  # noqa: PLC0414
from test_external_reliability import queue
from test_external_worker import Desk
from test_gateway import expire, run_of, wait
from test_membership import create
from websockets.sync.client import connect as connect_socket

import recovery
import server
from agents import gateway
from bridges import worker as supervisor
from core.local_db import local


class Network:
    """The connection of one worker. It can end before or after the server answers."""

    def __init__(self, client):
        self.client, self.cut = client, False
        self.lose_request: list[str] = []
        self.lose_answer: list[str] = []
        self.seen: list[tuple[str, int]] = []

    def request(self, method, path, **values):
        action = path.rsplit("/", 1)[1]
        if self.cut or action in self.lose_request:
            if not self.cut:
                self.lose_request.remove(action)
            raise httpx.ConnectError("No route")
        reply = self.client.request(method, path, **values)
        self.seen.append((action, reply.status_code))
        if action in self.lose_answer:
            self.lose_answer.remove(action)
            raise httpx.ReadError("Connection reset")
        return reply

    def answers(self, action):
        return [status for name, status in self.seen if name == action]


@pytest.fixture
def office(client, tmp_path):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, link = connect(client, headers, "Builder", WORK)
        yield Desk(client, headers, aid, link.token, tmp_path)


def supervised(office, name="one", http=None):
    worker = office.worker(name=name)
    worker.gateway = supervisor.Gateway(http or office.client, office.token)
    return worker


def trail(client, headers, rid):
    """What the mission's history says about one run."""
    history = client.get("/plan/events", headers=headers).json()
    return [
        (event["kind"].split(".", 1)[1], event["payload"].get("reason", ""))
        for event in history
        if event["payload"].get("run") == str(rid)
        and event["kind"]
        not in ("agent.run.progress", "agent.artifact.added", "agent.context.provided")
    ]


def deliverables(client, headers, rid):
    submission = run_of(client, headers, rid)["checkpoint"]["submission"]
    return [(item["name"], item["version"]) for item in submission["artifacts"]]


@pytest.mark.parametrize("lost", ["lose_request", "lose_answer"])
def test_connection_ends_at_every_step(office, lost):
    """Also exactly while reporting success, before or after the server has it."""
    rid = office.ask("work", "WRITE a note")
    http = Network(office.client)
    getattr(http, lost).extend(["register", "claim", "progress", "artifacts", "finish"])
    assert supervised(office, http=http).run(once=True) == ""
    assert not getattr(http, lost)
    run = office.run(rid)
    assert (run["state"], run["step_count"]) == ("verifying", 1)
    assert deliverables(office.client, office.headers, rid) == [("notes.md", 1)]
    kinds = [kind for kind, _ in trail(office.client, office.headers, rid)]
    assert kinds.count("run.running") == kinds.count("run.verifying") == 1


def test_partition_longer_than_the_lease(office, monkeypatch):
    """The cut off worker stops its tool. Another one finishes. The first adds nothing."""
    monkeypatch.setattr(gateway, "LEASE", 2)
    monkeypatch.setattr(gateway, "HEARTBEAT", 0.2)
    rid = office.ask("work", "HANG")
    http = Network(office.client)
    first = supervised(office, http=http)
    thread = threading.Thread(target=first.run, kwargs={"once": True})
    thread.start()
    office.wait(lambda: list((office.folder / "one/runs").glob("*/work/child.pid")))
    http.cut = True
    thread.join(20)
    assert not thread.is_alive()
    wait(office.client, office.headers, rid, "ready")
    second = Worker(office.client, office.token)
    second.register().raise_for_status()
    job = second.claim()
    assert (job["run"], job["attempt"]) == (rid, 2)
    second.finish(job).raise_for_status()
    assert "finish" not in dict(http.seen)
    assert trail(office.client, office.headers, rid) == [
        ("run.ready", ""),
        ("run.running", ""),
        ("run.ready", "The worker stopped responding."),
        ("run.recovery", "The worker stopped responding."),
        ("run.running", ""),
        ("run.verifying", ""),
    ]


def test_old_worker_finishes_after_reassignment(desk):
    client, headers, _, old = desk
    rid = queue(desk)
    lost = old.claim()
    old.upload(lost, "result.md", b"old").raise_for_status()
    old.upload(lost, "draft.md", b"old").raise_for_status()
    expire(rid)
    wait(client, headers, rid, "ready")
    new = Worker(client, old.token)
    new.register().raise_for_status()
    job = new.claim()
    # Each of the old worker's requests, while the new one works.
    assert old.upload(lost, "late.md", b"late").status_code == 409
    assert old.on(lost, "progress", json={"note": "Still here"}).status_code == 409
    for _ in range(3):
        assert old.finish(lost, summary="Old result").status_code == 409
    new.upload(job, "result.md", b"new").raise_for_status()
    new.finish(job, summary="New result").raise_for_status()
    assert old.finish(lost).status_code == 409
    submission = run_of(client, headers, rid)["checkpoint"]["submission"]
    assert submission["summary"] == "New result"
    # The lost attempt's files are no part of the result, and its name has one version.
    assert deliverables(client, headers, rid) == [("result.md", 2)]
    refused = events(client, headers, "agent.report.refused")
    assert [event["payload"]["attempt"] for event in refused] == [1]
    control(client, headers, rid, "accept").raise_for_status()
    assert old.finish(lost).status_code == new.finish(job).status_code == 409


def test_a_later_attempt_can_return_the_same_file(desk):
    client, headers, _, worker = desk
    rid = queue(desk)
    job = worker.claim()
    worker.upload(job, "a.md", b"one").raise_for_status()
    expire(rid)
    wait(client, headers, rid, "ready")
    job = worker.claim()
    worker.upload(job, "a.md", b"one").raise_for_status()
    worker.finish(job, "question", "Which one?").raise_for_status()
    control(client, headers, rid, "answer", message="The first").raise_for_status()
    # A finished attempt's files stay in the result, and a restored text is the latest.
    job = worker.claim()
    worker.upload(job, "a.md", b"two").raise_for_status()
    worker.upload(job, "b.md", b"b").raise_for_status()
    worker.finish(job, "question", "Sure?").raise_for_status()
    control(client, headers, rid, "answer", message="Undo a").raise_for_status()
    job = worker.claim()
    worker.upload(job, "a.md", b"one").raise_for_status()
    worker.finish(job).raise_for_status()
    assert deliverables(client, headers, rid) == [("a.md", 1), ("b.md", 1)]


def test_two_workers_with_one_identity(office):
    """A copied folder. The later start owns the work and the earlier one stops."""
    rid = office.ask("work", "HANG")
    first, second = supervised(office, "one"), supervised(office, "two")
    second.instance = first.instance
    first_result: list[str] = []
    thread = threading.Thread(target=lambda: first_result.append(first.run()))
    thread.start()
    try:
        office.wait(lambda: office.run(rid)["state"] == "running")
        second.register()
        assert office.run(rid)["checkpoint"]["reason"] == "The worker restarted."
        with pytest.raises(supervisor.Refused, match="took over"):
            first.gateway.send(
                "POST",
                "claim",
                json={
                    "instance": first.instance,
                    "process": first.process,
                    "key": uuid4().hex,
                },
            )
    finally:
        first.stop("The test ended.")
        thread.join(20)
    # The one that took over is not disturbed by a repeated registration of its own.
    key = {"instance": second.instance, "process": second.process, "key": uuid4().hex}
    job = second.gateway.send("POST", "claim", json=key).json()
    assert job["attempt"] == 2
    second.register()
    assert office.run(rid)["state"] == "running"
    seen = [
        (event["payload"]["released"], event["payload"]["replaced"])
        for kind in ("agent.worker.connected", "agent.worker.reconnected")
        for event in events(office.client, office.headers, kind)
    ]
    assert seen == [([], False), ([rid], True), ([], False)]
    second.lock.close()


def test_the_replaced_worker_ends_by_itself(office, monkeypatch):
    monkeypatch.setattr(gateway, "HEARTBEAT", 0.2)
    rid = office.ask("work", "HANG")
    first, second = supervised(office, "one"), supervised(office, "two")
    second.instance = first.instance
    result: list[str] = []
    thread = threading.Thread(target=lambda: result.append(first.run()))
    thread.start()
    office.wait(lambda: office.run(rid)["state"] == "running")
    second.register()
    thread.join(20)
    second.lock.close()
    assert result and "took over this identity" in result[0]


def test_result_after_the_task_changed(desk):
    """Work in progress cannot be edited. After it is stopped, its result is too late."""
    client, headers, aid, worker = desk
    rid = queue(desk)
    job = worker.claim()

    def edit():
        row = client.get("/plan/tasks", headers=headers).json()[0]
        body = {
            "key": "build",
            "title": "Changed",
            "assignee": aid,
            "instructions": "Something else",
            "criteria": "Works",
            "revision": row["revision"],
        }
        return client.put("/plan/tasks", headers=headers, json=body)

    assert edit().status_code == 409
    control(client, headers, rid, "cancel").raise_for_status()
    edit().raise_for_status()
    assert worker.finish(job, summary="For the old task").status_code == 409
    kinds = [kind for kind, _ in trail(client, headers, rid)]
    assert kinds[-3:] == ["run.cancelled", "run.decision", "report.refused"]
    again = start(client, headers, "build", allow_provider=True, key="again")
    fresh = worker.claim()
    assert fresh["run"] == again
    assert "Something else" in json.dumps(fresh["context"])
    # Neither the old lease nor the old run opens the new one.
    assert worker.finish({**job, "run": again}).status_code == 409
    worker.finish(fresh).raise_for_status()


def test_duplicate_completion(desk):
    client, headers, _, worker = desk
    rid = queue(desk, publish_findings=True)
    job = worker.claim()
    finding = [{"title": "Fact", "content": "Once"}]
    replies: list[int] = []

    def report(key):
        replies.append(worker.finish(job, key=key, findings=finding).status_code)

    # The same report repeated, and two others with their own keys, all at once.
    keys = ["same-key", "same-key", "other-key-1", "other-key-2"]
    threads = [threading.Thread(target=report, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(replies) in ([200, 200, 409, 409], [200, 409, 409, 409])
    kinds = [kind for kind, _ in trail(client, headers, rid)]
    assert kinds.count("run.verifying") == kinds.count("knowledge.published") == 1
    assert len(client.get("/knowledge", headers=headers).json()) == 1
    control(client, headers, rid, "accept").raise_for_status()
    assert control(client, headers, rid, "accept").status_code == 409
    assert worker.finish(job, key="same-key").status_code in (200, 409)
    assert len(events(client, headers, "agent.run.completed")) == 1


def test_progress_after_revocation(desk):
    client, headers, aid, worker = desk
    rid = queue(desk)
    job = worker.claim()
    held = client.get("/gateway", headers=headers).json()[0]["credentials"][0]["id"]
    client.delete(
        f"/gateway/agents/{aid}/credentials/{held}", headers=headers
    ).raise_for_status()
    assert worker.on(job, "progress", json={"note": "Late"}).status_code == 401
    assert worker.upload(job, "late.md", b"x").status_code == 401
    assert worker.finish(job).status_code == worker.beat(job).status_code == 401
    assert not events(client, headers, "agent.run.progress")
    assert not client.get("/files", headers=headers).json()
    new = Worker(client, credential(client, headers, aid)["token"])
    new.register().raise_for_status()
    again = new.claim() or (expire(rid), wait(client, headers, rid, "ready"))
    job = again if isinstance(again, dict) else new.claim()
    new.finish(job).raise_for_status()
    assert events(client, headers, "agent.credential.revoked")


def test_restored_database_and_a_worker_from_before(tmp_path, monkeypatch):
    """The archive is older than the work that the worker reports."""
    source, target = tmp_path / "source", tmp_path / "restored"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(source))
    with TestClient(server.app) as client:
        room = create(client)
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            mission(client, headers)
            aid, worker = connect(client, headers, "Builder")
            worker.register().raise_for_status()
            rid = queue((client, headers, aid, worker))
            job = worker.claim()
            worker.on(job, "progress", json={"session": "session-1"})
    with local(source) as url:
        recovery.backup(url, tmp_path / "archive")
    recovery.restore(tmp_path / "archive", target)
    monkeypatch.setenv("PG_LOCAL_DIR", str(target))
    with TestClient(server.app) as client:
        recovered(client, room)
        with client.websocket_connect("/stream") as ws:
            headers = owner(ws, room)
            late = Worker(client, worker.token, instance=worker.instance)
            assert late.finish(job).status_code == late.beat(job).status_code == 401
            kind, reason = trail(client, headers, rid)[-1]
            assert (kind, reason) == (
                "run.cancelled",
                "Agent run stopped during backup restore.",
            )
            # The same computer returns with a new key and gets new work, not the old lease.
            late.token = credential(client, headers, aid)["token"]
            late.register().raise_for_status()
            assert late.finish(job).status_code == 409
            assert late.claim() is None
            again = start(client, headers, "build", allow_provider=True, key="again")
            fresh = late.claim()
            assert (fresh["run"], fresh["session"]) == (again, None)
            late.finish(fresh).raise_for_status()
            control(client, headers, again, "accept").raise_for_status()
            assert len(events(client, headers, "agent.run.completed")) == 1


class Server:
    """The real server in its own process, so that it can be killed."""

    def __init__(self, folder):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.folder, self.url = folder, f"http://127.0.0.1:{self.port}"
        self.begin()

    def begin(self):
        settings = {**os.environ, "PG_LOCAL_DIR": str(self.folder / "postgres")}
        settings.pop("DATABASE_URL", None)
        command = [sys.executable, "-m", "uvicorn", "server:app", "--port"]
        self.process = subprocess.Popen(
            [*command, str(self.port)],
            env=settings,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(300):
            try:
                if httpx.get(self.url + "/ready", timeout=2).is_success:
                    return
            except httpx.TransportError:
                time.sleep(0.1)
        pytest.fail("The server did not start.")

    def kill(self):
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()


class Socket:
    """A room connection to the separate server, with the methods that key_join uses."""

    def __init__(self, url):
        self.link = connect_socket(url.replace("http", "ws", 1) + "/stream")

    def send_json(self, value):
        self.link.send(json.dumps(value))

    def receive_json(self):
        return json.loads(self.link.recv(timeout=10))


def test_server_is_killed_during_an_upload(tmp_path):
    """The worker waits, sends the file again and reports. No person has to help."""
    machine = Server(tmp_path)
    client = httpx.Client(base_url=machine.url, timeout=10)
    killed = threading.Event()

    def half():
        yield b"Written by"
        machine.kill()
        killed.set()
        yield b" the agent"

    class Dying(Network):
        def request(self, method, path, **values):
            if path.endswith("/artifacts") and not killed.is_set():
                values["content"] = half()
            return super().request(method, path, **values)

    try:
        room = create(client)
        headers = owner(Socket(machine.url), room)
        mission(client, headers)
        aid, link = connect(client, headers, "Builder", WORK)
        desk = Desk(client, headers, aid, link.token, tmp_path)
        rid = desk.ask("work", "WRITE a note")
        http = Dying(client)
        worker = supervised(desk, http=http)
        thread = threading.Thread(target=worker.run, kwargs={"once": True})
        thread.start()
        assert killed.wait(30)
        machine.begin()
        thread.join(40)
        assert not thread.is_alive()
        headers = owner(Socket(machine.url), room)
        run = run_of(client, headers, rid)
        assert (run["state"], run["step_count"]) == ("verifying", 1)
        assert deliverables(client, headers, rid) == [("notes.md", 1)]
        content = client.get("/files", headers=headers).json()
        assert len(content) == 1
    finally:
        machine.kill()
        client.close()
