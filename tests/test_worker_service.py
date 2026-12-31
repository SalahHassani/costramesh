"""Shared PostgreSQL workers can drain a queue without the API process."""

import os
import subprocess
import sys
import time

from fastapi.testclient import TestClient
from test_membership import create, key_join
from test_planning import spec

import server
from core.local_db import local


def wait_for(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("Worker condition did not become true before the deadline.")


def test_separate_workers_drain_one_artifact_job(tmp_path, monkeypatch):
    with local(tmp_path / "postgres", fresh=True) as url:
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("MESH_EMBEDDED_WORKER", "0")
        with (
            TestClient(server.app) as client,
            client.websocket_connect("/stream") as ws,
        ):
            room = create(client)
            auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
            assert client.get("/worker-ready").status_code == 503
            client.put(
                "/plan/mission",
                headers=auth,
                json={
                    "revision": 0,
                    "objective": "Verify a JSON document",
                },
            ).raise_for_status()
            client.put(
                "/plan/tasks", headers=auth, json=spec("document")
            ).raise_for_status()
            file = (
                client.post(
                    "/files",
                    headers={**auth, "X-Filename": "document.json"},
                    content=b'{"complete":true}',
                )
                .raise_for_status()
                .json()
            )
            job = (
                client.post(
                    "/runtime/checks",
                    headers=auth,
                    json={
                        "key": "verify",
                        "task": "document",
                        "profile": "json-document",
                        "file": file["id"],
                        "version": file["version"],
                    },
                )
                .raise_for_status()
                .json()
            )
            assert job["state"] == "queued"
            assert client.get("/runtime/health", headers=auth).json()["queue"] == [
                {"family": "artifact checks", "state": "queued", "count": 1}
            ]

        workers = [
            subprocess.Popen(
                [sys.executable, "-m", "worker_service", "--concurrency", "1"],
                env=os.environ.copy(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(2)
        ]
        try:

            def completed():
                with server.store.connect() as db:
                    return db.execute(
                        "select state from artifact_checks where id=%s", (job["id"],)
                    ).fetchone() == ("passed",) and db.execute(
                        "select count(*) from worker_heartbeats"
                    ).fetchone() == (2,)

            wait_for(completed)
            assert all(worker.poll() is None for worker in workers)
            with (
                TestClient(server.app) as client,
                client.websocket_connect("/stream") as ws,
            ):
                auth, _ = key_join(ws, room, "Owner", room["api_key"], True)
                assert client.get("/worker-ready").json()["ready"] is True
                status = (
                    client.get("/runtime/health", headers=auth)
                    .raise_for_status()
                    .json()
                )
                assert status["workers"] == status["lanes"] == 2
                assert status["queue"] == []
                events = (
                    client.get("/plan/events", headers=auth).raise_for_status().json()
                )
                assert (
                    sum(event["kind"] == "artifact.check.running" for event in events)
                    == 1
                )
                assert (
                    sum(event["kind"] == "artifact.check.passed" for event in events)
                    == 1
                )
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.terminate()
            for worker in workers:
                try:
                    worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
        with TestClient(server.app) as client:
            assert client.get("/worker-ready").status_code == 503
