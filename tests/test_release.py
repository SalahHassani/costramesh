import pytest

import schema
import server


def test_upgrade_rollback_and_forward_guard(client):
    assert client.get("/ready").json() == {"ready": True, "schema": 2}
    room = client.post("/sandboxes").json()
    with server.store.connect() as db:
        schema.rollback_indexes(db)
    assert client.get("/ready").status_code == 503
    with server.store.connect() as db:
        assert db.execute("select to_regclass('mesh_message_replay')").fetchone() == (
            None,
        )
        db.execute("drop table mesh_schema")
    for _ in range(2):
        server.store.setup(server.store.url)
    with server.store.connect() as db:
        assert db.execute("select invite from rooms").fetchone() == (
            room["sandbox_id"],
        )
        assert db.execute("select revision from mesh_schema").fetchall() == [(2,)]
        db.execute("update mesh_schema set revision=99")
    with pytest.raises(RuntimeError, match="Newer database"):
        server.store.setup(server.store.url)
    with server.store.connect() as db:
        assert db.execute("select revision from mesh_schema").fetchone() == (99,)
