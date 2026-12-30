"""Start two disposable loopback installations. Pass --interactive for manual review."""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from websockets.sync.client import connect


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Site:
    def __init__(self, root, port, peer_port, secret):
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.env = {
            **os.environ,
            "PG_LOCAL_DIR": str(root / str(port) / "postgres"),
            "MESH_PEER_PORT": str(peer_port),
            "MESH_PEER_SECRET": secret,
        }
        for name in ("DATABASE_URL", "MESH_VAULT_KEY", "MESH_EMBEDDED_WORKER"):
            self.env.pop(name, None)
        self.process: subprocess.Popen | None = None
        self.room: dict = {}
        self.headers: dict[str, str] = {}
        self.http = httpx.Client(base_url=self.url, trust_env=False, timeout=10)

    def start(self):
        assert self.process is None
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "server:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
                "--no-access-log",
            ],
            env=self.env,
        )
        for _ in range(150):
            if self.process.poll() is not None:
                raise RuntimeError("Demo service failed to start")
            try:
                if self.http.get("/ready").is_success:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        raise TimeoutError("Service not ready")

    def stop(self):
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=20)
            self.process = None

    @contextmanager
    def login(self):
        if not self.room:
            self.room = (
                self.http.post("/sandboxes", json={"security": "key", "name": "Admin"})
                .raise_for_status()
                .json()
            )
        with connect(self.url.replace("http:", "ws:") + "/stream", proxy=None) as ws:
            ws.send(
                json.dumps(
                    {
                        "name": "Admin",
                        "human": True,
                        "sandbox_id": self.room["sandbox_id"],
                        "api_key": self.room["api_key"],
                    }
                )
            )
            self.headers = {
                "Authorization": json.loads(ws.recv(timeout=10))["authorization"],
                "X-Owner": self.room["owner"],
            }
            try:
                yield
            finally:
                self.headers = {}

    def post(self, path, **body):
        return (
            self.http.post("/" + path, json=body, headers=self.headers)
            .raise_for_status()
            .json()
        )

    def status(self):
        return (
            self.http.get("/federation", headers=self.headers).raise_for_status().json()
        )

    def publish(self, text):
        s = self.post("missions", key=secrets.token_hex(12), instruction=text, limit=0)
        path = "missions/" + s["id"]
        s = self.post(
            path,
            revision=s["revision"],
            action="choose",
            selected="B",
            reason="Private owner reasoning",
        )
        s = self.post(path, revision=s["revision"], action="verify")
        state = self.status()
        return self.post(
            "federation/publish",
            mission=s["id"],
            digest=s["digest"],
            remote=state["remote"],
            seen=state["received"],
            previous=state["published"],
        )

    def sync(self):
        return self.post("federation/sync")


@contextmanager
def pair(interactive=False):
    a = 8791 if interactive else free_port()
    b = 8792 if interactive else free_port()
    while a == b:
        b = free_port()
    key = secrets.token_hex(32)
    with TemporaryDirectory() as root, ExitStack() as stack:
        sites = [Site(Path(root), a, b, key), Site(Path(root), b, a, key)]
        for site in sites:
            stack.callback(site.http.close)
            stack.callback(site.stop)
            site.start()
        yield sites


def demo(a, b):
    with a.login(), b.login():
        left = a.post("federation/open")
        right = b.post("federation/open")
        a.post("federation/pair", remote=right["local"])
        b.post("federation/pair", remote=left["local"])
        a.publish("Bring gloves.")
        first = b.sync()
        assert first["received"] == 1 and "Private owner" not in str(first)
        assert b.sync() == first
    b.stop()
    with a.login():
        assert a.http.post("/federation/sync", headers=a.headers).status_code == 502
        assert a.status()["received"] == 0
        a.publish("Withdraw this.")
        a.post("federation/withdraw/2")
        a.publish("Bring water.")
    a.stop()
    b.start()
    with b.login():
        b.publish("Bring tools.")
    a.start()
    with a.login(), b.login():
        one = a.sync()
        two = b.sync()
        assert one["conflict"] and two["conflict"]
        assert [x["seq"] for x in two["theirs"]] == [3, 1]
        assert "Withdraw this" not in str(two)
        assert one["theirs"] == two["ours"] and two["theirs"] == one["ours"]
        a.publish("Bring water and tools.")
        final = b.sync()
        assert not final["conflict"] and final == b.sync()
        assert final["theirs"] == a.status()["ours"]
        assert len(b.http.get("/missions", headers=b.headers).json()) == 1
        a.post("federation/withdraw/1")
        assert [x["seq"] for x in b.sync()["theirs"]] == [4, 3]
        a.post("federation/close")
        assert b.http.post("/federation/sync", headers=b.headers).status_code == 502
        print(
            "Two PostgreSQL installations passed offline edits, conflict review, withdrawal, reconnect and replay"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    with pair(args.interactive) as (first, second):
        if args.interactive:
            print("Temporary peers ready", first.url, second.url, flush=True)
            try:
                while all(
                    site.process and site.process.poll() is None
                    for site in (first, second)
                ):
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
        else:
            demo(first, second)
