"""M88: an app account that cannot rewrite the records, fair limits for members, and a
vault key that can be replaced."""

import psycopg
import pytest
from test_connect import room

import server
import vault_rotate
from security import vault


def test_the_app_account_cannot_rewrite_the_records(client):
    # No page stays open: the test client cannot close one whose sandbox is gone.
    made = client.post("/sandboxes", json={"name": "sam", "security": "key"}).json()
    with server.store.connect() as db:
        db.execute(
            "insert into audit(room,actor,action) select id,'sam','x' from rooms"
        )
    for wrong in (
        "delete from audit",
        "update audit set actor='x'",
        "truncate security_events",
        "delete from work_events",
        "alter table audit disable trigger append_only",
        "delete from rooms",
        "update mesh_schema set revision=1",
    ):
        with server.store.connect() as db:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(wrong)
            db.rollback()
    # Closing and expiry still remove a sandbox with its records.
    closed = client.post(
        "/admin",
        json={
            "sandbox_id": made["sandbox_id"],
            "owner": made["owner"],
            "action": "close",
        },
    )
    assert closed.status_code == 200, closed.text
    with server.store.connect() as db:
        assert db.execute("select count(*) from audit").fetchone() == (0,)
    client.post("/sandboxes", json={"name": "sam", "security": "key"})
    with server.store.connect() as db:
        db.execute("update rooms set expires=now()-interval '1 second'")
    server.store.expire()
    with server.store.connect() as db:
        assert db.execute("select count(*) from rooms").fetchone() == (0,)


def test_a_flooding_member_waits_while_others_work(client, monkeypatch):
    _made, headers = room(client)
    _other, others = room(client)
    monkeypatch.setenv("MESH_MEMBER_READS", "5")
    answers = [client.get("/chat/agents", headers=headers) for _ in range(7)]
    assert answers[-1].status_code == 429
    assert "Wait" in answers[-1].json()["detail"] and answers[-1].headers["Retry-After"]
    assert client.get("/chat/agents", headers=others).status_code == 200
    server.rates.reset()
    monkeypatch.setenv("MESH_ADDRESS_REQUESTS", "3")
    codes = [client.get("/chat/agents", headers=headers).status_code for _ in range(5)]
    assert codes[-1] == 429 and client.get("/ready").status_code == 200


def test_the_vault_key_changes_and_saved_keys_still_open(client, tmp_path):
    old, new = b"o" * 32, b"n" * 32
    made, _headers = room(client)
    with server.store.connect() as db:
        number = db.execute(
            "select id from rooms where invite=%s", (made["sandbox_id"],)
        ).fetchone()[0]
        context = vault.hosted_context(number)
        data_key = b"d" * 32
        db.execute(
            "insert into installations(room,plugin) select %s,'hosted' on conflict do nothing",
            (number,),
        )
        db.execute(
            "insert into credentials values(%s,'hosted',%s,%s)",
            (
                number,
                vault.seal(old, data_key, context),
                vault.seal(data_key, b"secret", context),
            ),
        )
        assert vault_rotate.reseal(db, old, new) == 1
        assert vault_rotate.reseal(db, old, new) == 0
        wrapped, text = db.execute(
            "select wrapped,ciphertext from credentials"
        ).fetchone()
        assert (
            vault.unseal(vault.unseal(new, wrapped, context), text, context)
            == b"secret"
        )
