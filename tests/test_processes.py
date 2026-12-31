"""Two real API processes on one database: what a second one must know, and what
happens when one leaves in order or falls over."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

import server
from core import api_state


class Api:
    """One process of the API, as an operator starts it."""

    def __init__(self, url, **environment):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server:app", "--port", str(self.port)]
            + ["--log-level", "error", "--timeout-graceful-shutdown", "5"],
            cwd=Path(server.__file__).parent,
            env={
                **os.environ,
                "DATABASE_URL": url,
                "MESH_EMBEDDED_WORKER": "0",
                **environment,
            },
        )
        self.web = httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}", trust_env=False, timeout=10
        )

    def ready(self):
        for _ in range(150):
            try:
                if self.web.get("/ready").is_success:
                    return self
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        raise AssertionError("The process did not start.")

    def page(self, room, cursor=0, **more):
        page = connect(f"ws://127.0.0.1:{self.port}/stream", proxy=None).__enter__()
        page.send(
            json.dumps(
                {
                    "sandbox_id": room["sandbox_id"],
                    "name": "Owner",
                    "human": True,
                    "api_key": room["api_key"],
                    "cursor": cursor,
                    **more,
                }
            )
        )
        return page, json.loads(page.recv(10))

    def end(self, number=signal.SIGKILL):
        if self.process.poll() is None:
            self.process.send_signal(number)
        return self.process.wait(30)


@pytest.fixture
def pair(client):
    """Both use the database that the test client has started."""
    both = [Api(server.store.url, MESH_DRAIN_SECONDS="2") for _ in range(2)]
    try:
        yield [api.ready() for api in both]
    finally:
        for api in both:
            api.end()


def sandbox(api):
    body = {"security": "key", "name": "Owner", "persistent": True}
    return api.web.post("/sandboxes", json=body).raise_for_status().json()


def note(api, headers, text):
    body = {"text": text, "source": "test"}
    return api.web.post("/memory", headers=headers, json=body)


def test_a_page_on_one_process_works_with_the_other(pair):
    first, second = pair
    room = sandbox(first)
    page, joined = first.page(room)
    headers = {"Authorization": joined["authorization"]}
    assert note(second, headers, "Written through the other process").is_success
    assert second.web.get("/workspace", headers=headers).json()["memory"]
    # The database has the session, and nothing that opens it.
    with psycopg.connect(server.store.url) as db:
        stored = str(db.execute("select * from api_sessions").fetchall())
    assert joined["authorization"][7:] not in stored and room["api_key"] not in stored
    page.close()
    for _ in range(50):
        if second.web.get("/messages", headers=headers).status_code == 401:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("The session outlived its page.")


def test_a_message_reaches_pages_of_the_other_process(pair):
    first, second = pair
    room = sandbox(first)
    one, _ = first.page(room)
    order = {"sandbox_id": room["sandbox_id"], "owner": room["owner"]}
    # A revocation through one process ends the page at the other.
    two, _ = second.page(room)
    recovered = first.web.post(
        "/admin", json={**order, "action": "recover", "name": "Owner"}
    ).json()
    for page in (one, two):
        with pytest.raises(ConnectionClosed) as closed:
            while True:
                page.recv(10)
        assert closed.value.rcvd and closed.value.rcvd.code == 1008
    page, joined = second.page({**room, "api_key": recovered["api_key"]})
    assert joined["type"] == "joined"
    page.close()


def test_a_process_that_leaves_says_so_and_finishes(pair):
    first, second = pair
    room = sandbox(first)
    page, joined = first.page(room)
    headers = {"Authorization": joined["authorization"]}
    waiting = first.web.build_request("GET", "/wait/task?seconds=1", headers=headers)
    first.process.send_signal(signal.SIGTERM)
    answers = []
    # It still works while a load balancer finds out, but says that it leaves.
    for _ in range(30):
        answers.append(first.web.get("/ready").status_code)
        if answers[-1] == 503:
            break
        time.sleep(0.05)
    assert answers[-1] == 503 and second.web.get("/ready").is_success
    assert first.web.send(waiting).status_code == 200
    with pytest.raises(ConnectionClosed) as closed:
        while True:
            page.recv(10)
    # "Service restart": the page should come again.
    assert closed.value.rcvd and closed.value.rcvd.code == 1012
    assert first.process.wait(15) in (0, -signal.SIGTERM)
    # Its sessions ended with it, and the page goes on at the other process.
    assert second.web.get("/messages", headers=headers).status_code == 401
    again, joined = second.page(room)
    assert joined["type"] == "joined"
    again.close()


def test_a_lost_process_takes_its_sessions_along(pair):
    first, second = pair
    room = sandbox(first)
    _, joined = first.page(room)
    headers = {"Authorization": joined["authorization"]}
    first.end(signal.SIGKILL)
    assert second.web.get("/messages", headers=headers).is_success
    with psycopg.connect(server.store.url) as db:
        db.execute(
            """update api_processes set seen=seen-%s*interval '1 second'
            where id=(select process from api_sessions)""",
            (api_state.ALIVE + 5,),
        )
    assert second.web.get("/messages", headers=headers).status_code == 401
    assert second.page(room)[1]["type"] == "joined"


def test_a_process_that_was_given_up_lets_its_pages_connect_again(pair):
    """Its computer slept, or the database was away. The others removed its sessions."""
    first, _ = pair
    room = sandbox(first)
    page, _ = first.page(room)
    with psycopg.connect(server.store.url) as db:
        db.execute("delete from api_processes")
    with pytest.raises(ConnectionClosed) as closed:
        while True:
            page.recv(api_state.BEAT + 5)
    assert closed.value.rcvd and closed.value.rcvd.code == 1012
    headers = {"Authorization": first.page(room)[1]["authorization"]}
    assert first.web.get("/messages", headers=headers).is_success


def test_connections_of_one_address_are_counted_together(client):
    apis = [Api(server.store.url, MESH_CONNECTIONS_PER_ADDRESS="3") for _ in range(2)]
    try:
        first, second = (api.ready() for api in apis)
        room = sandbox(first)
        pages = [first.page(room)[0], second.page(room)[0], first.page(room)[0]]
        with pytest.raises(ConnectionClosed) as closed:
            second.page(room)
        assert closed.value.rcvd and closed.value.rcvd.code == 1013  # "Try again later"
        pages.pop().close()
        time.sleep(0.5)
        assert second.page(room)[1]["type"] == "joined"
    finally:
        for api in apis:
            api.end()


def test_refused_requests_are_counted_together(client):
    limits = {"MESH_OPEN_PER_MINUTE": "4", "MESH_REFUSED_PER_MINUTE": "4"}
    apis = [Api(server.store.url, **limits) for _ in range(2)]
    try:
        first, second = (api.ready() for api in apis)
        order = {"sandbox_id": "none", "owner": "none", "action": "close"}
        codes = [
            api.web.post("/admin", json=order).status_code
            for api in (first, second, first, second, first)
        ]
        assert codes == [404, 404, 404, 404, 429]
        blocked = first.web.get("/ready")
        assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
        # A wrong key counts as well, and the other process has its own memory of it.
        bad = {"Authorization": "Bearer no"}
        for _ in range(5):
            assert second.web.get("/messages", headers=bad).status_code == 401
        assert second.web.get("/messages", headers=bad).status_code == 429
    finally:
        for api in apis:
            api.end()


def test_metrics_need_their_token_and_name_nobody(client, monkeypatch):
    for wrong in ("", "Bearer ", "Bearer numbers"):
        denied = client.get("/metrics", headers={"Authorization": wrong})
        assert denied.status_code == 401
    monkeypatch.setenv("MESH_METRICS_TOKEN", "numbers")
    assert client.get("/metrics").status_code == 401
    client.post("/sandboxes", json={"security": "key", "name": "Verysecretname"})
    answer = client.get("/metrics", headers={"Authorization": "Bearer numbers"})
    assert "costramesh_sandboxes 1\n" in answer.text
    assert "costramesh_processes 1\n" in answer.text
    assert "Verysecretname" not in answer.text and "sbx_" not in answer.text
