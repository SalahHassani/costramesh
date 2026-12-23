"""Isolated runs. The container part needs an engine and the image of agent_image.Dockerfile:

docker build -t costramesh-test -f tests/agent_image.Dockerfile tests
MESH_TEST_IMAGE=$(docker image inspect --format '{{.Id}}' costramesh-test) pytest tests/test_isolation.py
"""

import json
import os
import socket
import subprocess
import threading
import time

import pytest
from office_team import control
from test_external_worker import Desk, desk

from bridges import isolation, storage
from bridges import worker as supervisor
from bridges.runtimes import RUNTIMES, Options

__all__ = ["desk"]
IMAGE = os.getenv("MESH_TEST_IMAGE", "")
ENGINE = os.getenv("MESH_TEST_ENGINE", "docker")
DIGEST = "sha256:" + "a" * 64
contained = pytest.mark.skipif(not IMAGE, reason="needs MESH_TEST_IMAGE")
KEY = "sk-test-0123456789abcdef"


@pytest.fixture
def engine(monkeypatch, tmp_path):
    path = tmp_path / "bin"
    path.mkdir()
    (path / "docker").write_text("#!/bin/sh\nexit 0\n")
    (path / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{path}:{os.environ['PATH']}")


def test_settings_that_would_weaken_the_container_are_refused(engine, monkeypatch):
    make = isolation.Container.configure
    make("docker", DIGEST, hosts=frozenset({"api.anthropic.com"}))
    for name, image, values in (
        ("sh", DIGEST, {}),
        ("docker", "costramesh-agent:latest", {}),
        ("docker", "--privileged", {}),
        ("docker", DIGEST, {"hosts": frozenset({"*"})}),
        ("docker", DIGEST, {"hosts": frozenset({"a.example\r\nx"})}),
        ("docker", DIGEST, {"secrets": ("KEY=value",)}),
    ):
        with pytest.raises(ValueError):
            make(name, image, **values)
    monkeypatch.setattr(os, "getuid", lambda: 0)
    with pytest.raises(ValueError):
        make("docker", DIGEST)


def test_container_receives_only_its_run_and_the_named_secret(
    engine, monkeypatch, tmp_path
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("OTHER_KEY", "must-stay-here")
    box = isolation.Container.configure(
        "docker", DIGEST, secrets=("ANTHROPIC_API_KEY",), memory=512
    )
    home = tmp_path / "run"
    (home / "work").mkdir(parents=True)
    with isolation.Cell(box, "r1", "w1", home, "read") as cell:
        command = cell.command(["claude", "-p"])
        assert (cell.folder / "net" / "proxy.sock").exists()
    text = " ".join(command)
    for needed in (
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=512m --memory-swap=512m",
        "--pids-limit=512",
        "--pull=never",
        f"source={home / 'work'},destination=/work,readonly",
    ):
        assert needed in text
    assert KEY not in text and "--env=ANTHROPIC_API_KEY" in command
    assert "OTHER_KEY" not in text and "OTHER_KEY" not in box.environment()
    sources = [part for part in command if part.startswith("type=bind")]
    assert len(sources) == 5 and not any(os.environ["HOME"] + "," in s for s in sources)
    assert not cell.folder.exists()


def ask(path, line):
    with socket.socket(socket.AF_UNIX) as link:
        link.settimeout(10)
        link.connect(str(path))
        link.sendall(line.encode() + b"\r\nHost: x\r\n\r\n")
        return link.recv(100).split(b"\r\n")[0].decode()


def test_proxy_connects_only_to_named_public_hosts(tmp_path, monkeypatch):
    log = tmp_path / "network.jsonl"
    proxy = isolation.Proxy(tmp_path / "p", {"good.example", "inside.example"}, log)
    answers = {"good.example": "93.184.216.34", "inside.example": "10.0.0.5"}

    def look_up(host, port, **_):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers[host], port))]

    monkeypatch.setattr(isolation.socket, "getaddrinfo", look_up)
    try:
        for line in (
            "CONNECT bad.example:443 HTTP/1.1",
            "CONNECT good.example:22 HTTP/1.1",
            "CONNECT good.example.bad.example:443 HTTP/1.1",
            "GET http://good.example/ HTTP/1.1",
            "CONNECT 127.0.0.1:443 HTTP/1.1",
        ):
            assert "403" in ask(tmp_path / "p", line), line
        # A name that leads into the private network is refused after it was resolved.
        assert "502" in ask(tmp_path / "p", "CONNECT inside.example:443 HTTP/1.1")
    finally:
        proxy.close()
    assert {"bad.example", "127.0.0.1"} <= proxy.blocked
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert [item["allowed"] for item in entries] == [False] * 5 + [True]
    assert "private" in entries[-1]["error"]


def test_proxy_relays_and_ends_with_its_run(tmp_path, monkeypatch):
    server = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setattr(
        isolation,
        "public_address",
        lambda host, port: (socket.AF_INET, server.getsockname()),
    )
    proxy = isolation.Proxy(tmp_path / "p", {"good.example"}, tmp_path / "log")
    with socket.socket(socket.AF_UNIX) as link:
        link.settimeout(10)
        link.connect(str(tmp_path / "p"))
        link.sendall(b"CONNECT good.example:443 HTTP/1.1\r\n\r\nearly")
        assert b"200" in link.recv(100)
        far, _ = server.accept()
        assert far.recv(100) == b"early"
        far.sendall(b"answer")
        assert link.recv(100) == b"answer"
        proxy.close()
        assert link.recv(100) == b""
        far.close()
    server.close()


def test_run_that_needs_isolation_waits_for_an_isolated_worker(desk):
    rid = desk.ask("wait", "WRITE", external={"access": "write", "isolated": True})
    worker = desk.worker()
    worker.register()
    claim = {
        "instance": worker.instance,
        "process": worker.process,
        "key": "first-claim",
    }
    assert worker.gateway.send("POST", "claim", json=claim).json() is None
    assert desk.run(rid)["state"] == "ready"
    # A worker checks this too, whatever the server offers.
    job = supervisor.Job({"run": rid, "lease": rid, "policy": {"isolated": True}})
    given = []
    worker.give_back = lambda *values: given.append(values[1:])
    worker.execute(job)
    assert given == [("This run needs an isolated worker.", False)]


def test_named_secrets_never_return_to_the_sandbox(desk, tmp_path):
    gateway = supervisor.Gateway(desk.client, desk.token, [KEY, "short"])
    assert gateway.clean({"a": [f"x {KEY} short"]}) == {"a": ["x [removed] short"]}
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / "leak").write_text("x" * storage.CHUNK + KEY)
    found = storage.collect(tmp_path / "w", secrets=(b"cmw_secret", KEY.encode()))
    assert not found.files and "key" in found.skipped["leak"]


class Boxed(Desk):
    def worker(self, runtime="claude", name="agent", **values):
        settings = values.pop("settings", {})
        kind = RUNTIMES[runtime]
        box = isolation.Container.configure(
            ENGINE,
            IMAGE,
            **{
                "hosts": frozenset(kind.hosts),
                "secrets": kind.keys,
                "memory": 256,
                "processes": 64,
                **settings,
            },
        )
        return supervisor.Worker(
            supervisor.Gateway(self.client, self.token, [KEY]),
            kind("", box),
            self.folder / name,
            Options(),
            **values,
        )

    def left(self):
        return subprocess.run(
            [ENGINE, "ps", "-aq", f"--filter=label={isolation.LABEL}"],
            capture_output=True,
            check=True,
        ).stdout


@pytest.fixture
def boxed(desk, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("CODEX_API_KEY", KEY)
    return Boxed(desk.client, desk.headers, desk.aid, desk.token, desk.folder)


UNTRUSTED = {"access": "write", "commands": True, "isolated": True}


@contained
def test_untrusted_run_reaches_nothing_but_its_own_run(boxed, tmp_path):
    private = tmp_path / "private.txt"
    private.write_text("private")
    rid = boxed.ask("probe", f"PROBE {private} now", external=UNTRUSTED)
    boxed.worker().run(once=True)
    run = boxed.run(rid)
    assert run["state"] == "verifying", run
    home = boxed.folder / "agent" / "runs" / rid
    seen = json.loads((home / "work" / "probe.json").read_text())
    for refused in ("host_file", "root", "tool", "entry", "direct", "names"):
        assert seen[refused].startswith("refused"), (refused, seen[refused])
    assert not seen["engine"] and int(seen["capabilities"], 16) == 0
    assert seen["user"] == os.getuid() != 0 and seen["home"] == []
    assert "MESH_WORKER_TOKEN" not in seen["variables"]
    assert not {"PG_DSN", "SSH_AUTH_SOCK", "DOCKER_HOST"} & {*seen["variables"]}
    assert all("403" in seen[name] for name in ("other", "port", "metadata"))
    assert "403" not in seen["allowed"]
    assert seen["processes"].startswith("refused")
    submission = run["checkpoint"]["submission"]
    assert KEY not in json.dumps(run) and "[removed]" in submission["summary"]
    assert "example.com" in submission["limitations"]
    assert "leak.txt" in submission["limitations"]
    assert run["steps"][0]["route"]["isolation"] == "container"
    log = (home / "network.jsonl").read_text()
    assert '"example.com", "allowed": false' in log
    assert not boxed.left()


@contained
def test_read_only_run_cannot_change_its_folder(boxed):
    limits = {"access": "read", "isolated": True}
    rid = boxed.ask("read", "WRITE a note", external=limits, max_steps=2)
    boxed.worker().run(once=True)
    assert boxed.run(rid)["state"] != "verifying"
    assert not (boxed.folder / "agent" / "runs" / rid / "work" / "notes.md").exists()


@contained
@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_isolated_session_continues_after_an_answer(boxed, runtime):
    rid = boxed.ask("ask", "ASK first", external=UNTRUSTED)
    boxed.worker(runtime).run(once=True)
    control(
        boxed.client, boxed.headers, rid, "answer", message="Use blue"
    ).raise_for_status()
    boxed.worker(runtime).run(once=True)
    assert boxed.run(rid)["checkpoint"]["submission"]["summary"] == "Resumed"


@contained
def test_memory_and_time_limits_end_the_container(boxed):
    rid = boxed.ask("memory", "MEMORY", external=UNTRUSTED)
    boxed.worker().run(once=True)
    assert boxed.run(rid)["state"] != "verifying"
    control(boxed.client, boxed.headers, rid, "cancel").raise_for_status()
    other = boxed.ask("hang", "HANG", external=UNTRUSTED)
    boxed.worker(timeout=5).run(once=True)
    run = boxed.run(other)
    assert run["state"] == "failed" and "5 seconds" in json.dumps(run)
    assert not boxed.left()


@contained
def test_restarted_worker_removes_the_container_it_left(boxed):
    worker = boxed.worker()
    box = worker.container
    process = subprocess.Popen(
        [
            *box.arguments("costramesh-test-left", worker.instance),
            "--entrypoint=sleep",
            IMAGE,
            "300",
        ]
    )
    for _ in range(100):
        if boxed.left():
            break
        time.sleep(0.1)
    thread = threading.Thread(target=worker.recover)
    thread.start()
    thread.join(60)
    process.wait(30)
    assert not boxed.left()
