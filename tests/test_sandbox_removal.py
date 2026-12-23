"""A sandbox can always be removed, whatever its mission holds."""

from pathlib import Path

import psycopg
from fastapi.testclient import TestClient
from gateway_worker import connect
from office_team import mission, owner, start, task
from test_membership import create
from test_worker_safety import queue_check

import schema
import server


def fill(client, room):
    """Leave a held run, a lease, a check and tasks behind."""
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder")
        task(client, headers, "notes", aid)
        start(client, headers, "notes", allow_provider=True)
        worker.register().raise_for_status()
        assert worker.claim()
        queue_check(client, headers, "data.json", b"{}", "json-document")


def rooms():
    with server.store.connect() as db:
        return [
            db.execute(f"select count(*) from {table}").fetchone()[0]
            for table in ("rooms", "assignments", "work_tasks", "agent_runs", "agents")
        ]


def test_a_sandbox_with_running_work_can_be_closed(client):
    room = create(client)
    fill(client, room)
    body = {"sandbox_id": room["sandbox_id"], "owner": room["owner"]}
    reply = client.post("/admin", json={**body, "action": "close"})
    assert reply.raise_for_status().json() == {"closed": True}
    assert rooms() == [0] * 5


def test_expired_work_does_not_stop_the_next_start(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    with TestClient(server.app) as client:
        fill(client, create(client))
        with server.store.connect() as db:
            db.execute("update rooms set expires=now()-interval '1 second'")
    with TestClient(server.app) as client:
        assert client.get("/ready").status_code == 200
        assert rooms() == [0] * 5


def test_a_failed_cleanup_is_tried_again(client, monkeypatch):
    calls = []

    def broken():
        calls.append(1)
        raise psycopg.IntegrityError

    monkeypatch.setattr(server.store, "expire", broken)
    server.expire()
    server.expire()
    assert len(calls) == 2


def test_people_with_work_are_still_protected_from_removal(client):
    fill(client, create(client))
    with server.store.connect() as db:
        try:
            db.execute("delete from assignments")
        except psycopg.errors.ForeignKeyViolation:
            return
    raise AssertionError("A member with work was removed.")


def test_new_tables_cannot_block_the_removal_of_a_sandbox(client):
    with server.store.connect() as db:
        blocking = db.execute(
            """select conrelid::regclass::text,conname from pg_constraint
            where contype='f' and confdeltype<>'c' and not condeferrable"""
        ).fetchall()
    assert blocking == []


def test_release_guide_names_the_current_schema():
    guide = Path(__file__).parents[1] / "docs" / "release.md"
    text = guide.read_text()
    assert f"schema revision {schema.VERSION}." in text
    assert f"the current schema revision, {schema.VERSION}." in text
