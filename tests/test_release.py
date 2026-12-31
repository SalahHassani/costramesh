import json
import random

import pytest

import schema
import server
from core.local_db import local


def test_upgrade_rollback_and_forward_guard(client):
    assert "Release review" in client.get("/release").text
    assert client.get("/ready").json() == {"ready": True, "schema": schema.VERSION}
    room = client.post("/sandboxes").json()
    with server.store.owner() as db:
        db.execute("create schema legacy_m4")
        db.execute("set local search_path to legacy_m4")
        db.execute("""
            create table mesh_schema(revision int);
            insert into mesh_schema values(2);
            create table messages(room int,id int);
            create table missions(room int,owner text,created timestamptz);
            create index mesh_message_replay on messages(room,id);
            create index mesh_mission_list on missions(room,owner,created desc)
        """)
        schema.rollback_indexes(db)
        assert db.execute("select revision from mesh_schema").fetchone() == (1,)
        assert (
            db.execute(
                "select indexname from pg_indexes where schemaname='legacy_m4'"
            ).fetchall()
            == []
        )
        db.execute("drop schema legacy_m4 cascade")
    for _ in range(2):
        server.store.setup(server.store.owner_url)
    with server.store.owner() as db:
        assert db.execute("select invite from rooms").fetchone() == (
            room["sandbox_id"],
        )
        assert db.execute("select revision from mesh_schema").fetchall() == [
            (schema.VERSION,)
        ]
        db.execute("update mesh_schema set revision=99")
    with pytest.raises(RuntimeError, match="Newer database"):
        server.store.setup(server.store.owner_url)
    with server.store.owner() as db:
        assert db.execute("select revision from mesh_schema").fetchone() == (99,)


def test_recovery(client, tmp_path):
    import time

    from test_room import key_join

    import recovery

    room = client.post(
        "/sandboxes", json={"security": "key", "name": "Alex", "persistent": True}
    ).json()
    request = (
        client.post(
            "/membership/requests",
            json={
                "code": room["invitation_code"],
                "name": "Applicant",
            },
        )
        .raise_for_status()
        .json()
    )

    archive = tmp_path / "archive"
    target = tmp_path / "restored"
    with (
        client.websocket_connect("/stream") as ws,
        client.websocket_connect("/stream") as worker,
    ):
        h, _ = key_join(ws, room, "Alex", room["api_key"], True)
        auth = {**h, "X-Owner": room["owner"]}
        client.put(
            "/plan/mission",
            headers=h,
            json={
                "revision": 0,
                "objective": "Keep the work after restore",
            },
        ).raise_for_status()
        client.post("/agents", headers=h, json={"name": "Ada"}).raise_for_status()
        token = client.post("/keys", headers=auth, json={"name": "Reader"}).json()[
            "api_key"
        ]
        reader, _ = key_join(worker, room, "Reader", token)
        s = (
            client.post(
                "/missions",
                headers=h,
                json={"key": "job", "reader": "Reader", "strict": False},
            )
            .raise_for_status()
            .json()
        )
        path = "/reader/jobs/" + s["id"]
        packet = (
            client.post(
                path,
                headers=reader,
                json={"version": 1, "revision": s["revision"], "action": "accept"},
            )
            .raise_for_status()
            .json()
        )
        client.post(
            "/files",
            headers={**h, "X-Filename": "sample.bin"},
            content=random.Random(42).randbytes(1048576),
        ).raise_for_status()
        with server.store.owner() as db:
            db.execute(
                "insert into messages(room,name,body,nonce) select id,'Alex','demo','1' from rooms"
            )
            db.execute("insert into installations select id,'github',1 from rooms")
            db.execute(
                "insert into outbound_requests(id,room,plugin,applicant,state) select 'demo',id,'github','Reader','approved' from rooms"
            )
        with server.store.owner() as db:
            # A home computer has its own time zone, and the restored copy another one.
            name = db.execute("select current_database()").fetchone()[0]
            db.execute(f"alter database {name} set timezone to 'Asia/Kolkata'")
        before = recovery.backup(server.store.owner_url, archive)
        assert before["messages"] == before["versions"] == before["missions"] == 1
        assert before["bytes"] == 1048576
        assert before["all"]["tables"]["agents"]["rows"] == 1
        assert before["all"]["tables"]["membership_requests"]["rows"] == 1
        client.post(
            "/missions/" + s["id"],
            headers=h,
            json={"action": "cancel", "revision": packet["revision"]},
        ).raise_for_status()
        assert (
            client.post(
                path,
                headers=reader,
                json={"version": 1, "revision": packet["revision"], "action": "return"},
            ).status_code
            == 404
        )
    start = time.monotonic()
    report = recovery.restore(archive, target)
    elapsed = time.monotonic() - start
    print(
        f"Restore {elapsed:.3f}s, archive {(archive / 'database.dump').stat().st_size} bytes"
    )
    assert report == {"verified": before, "cancelled_jobs": 1, "suspended_members": 2}
    with local(target) as url:
        restored = server.StorageBackend()
        restored.setup(url)
        with restored.connect() as db:
            assert db.execute("select state from outbound_requests").fetchone() == (
                "cancelled",
            )
            assert not db.execute("select * from reader_jobs").fetchall()
            assert not db.execute("select * from sandbox_invites").fetchall()
            assert db.execute(
                "select state from membership_requests where id=%s", (request["id"],)
            ).fetchone() == ("rejected",)
            assert db.execute("select name from agents").fetchone() == ("Ada",)
            assert db.execute(
                "select content->>'objective' from primary_mission_versions"
            ).fetchone() == ("Keep the work after restore",)
            assert db.execute(
                "select kind from mission_events order by revision desc limit 1"
            ).fetchone() == ("mission.cancelled",)
    with pytest.raises(FileExistsError):
        recovery.restore(archive, target)
    manifest = archive / "manifest.json"
    data = json.loads(manifest.read_text())
    data["inventory"]["messages"] += 1
    manifest.write_text(json.dumps(data))
    failed = tmp_path / "failed"
    with pytest.raises(ValueError, match="differs"):
        recovery.restore(archive, failed)
    with (
        local(failed) as url,
        pytest.raises(RuntimeError, match="Incomplete restore"),
    ):
        server.StorageBackend().setup(url)
    with (archive / "database.dump").open("ab") as f:
        f.write(b"damaged")
    with pytest.raises(ValueError, match="integrity"):
        recovery.restore(archive, tmp_path / "another")
