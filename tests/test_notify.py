import json

import pytest
from psycopg.types.json import Jsonb

import server
from web import notify


def waiting(client, title):
    """A protected sandbox with one result that waits for a person."""
    made = client.post("/sandboxes", json={"name": "Ada", "security": "key"}).json()
    with server.store.connect() as db:
        room = db.execute(
            "select id from rooms where invite=%s", (made["sandbox_id"],)
        ).fetchone()[0]
        db.execute(
            "insert into tasks(room,id,body) values(%s,%s,%s)",
            (
                room,
                title,
                Jsonb(
                    {"title": title, "status": "review", "revision": 3, "owner": "Ada"}
                ),
            ),
        )
    return made


def test_a_notice_goes_once_and_says_nothing_private(client):
    made = waiting(client, "salary-review")
    sent: list[str] = []
    seen: set[str] = set()
    notify.check(server.store, sent.append, seen)
    assert len(sent) == 1
    text = json.dumps(sent)
    for private in (
        "salary",
        "Ada",
        made["sandbox_id"],
        made["api_key"],
        made["owner"],
    ):
        assert private not in text
    notify.check(server.store, sent.append, seen)
    assert len(sent) == 1
    waiting(client, "another")
    notify.check(server.store, sent.append, seen)
    assert len(sent) == 2


def test_a_failed_delivery_is_tried_again(client):
    waiting(client, "one")
    seen: set[str] = set()

    def broken(_):
        raise OSError("no network")

    with pytest.raises(OSError):
        notify.check(server.store, broken, seen)
    sent: list[str] = []
    notify.check(server.store, sent.append, seen)
    assert len(sent) == 1


def test_only_an_encrypted_or_local_address_is_accepted(monkeypatch):
    monkeypatch.delenv("MESH_NOTIFY_URL", raising=False)
    assert notify.configuration() is None
    monkeypatch.setenv("MESH_NOTIFY_URL", "http://example.com/topic")
    with pytest.raises(ValueError):
        notify.configuration()
    monkeypatch.setenv("MESH_NOTIFY_URL", "https://ntfy.sh/a-long-secret-topic")
    assert notify.configuration() == ("https://ntfy.sh/a-long-secret-topic", "")
    monkeypatch.setenv("MESH_PUBLIC_URL", "https://mesh.example")
    assert notify.configuration()[1] == "https://mesh.example"
    monkeypatch.setenv("MESH_PUBLIC_URL", "https://mesh.example/?key=cm_abc")
    with pytest.raises(ValueError):
        notify.configuration()


def test_many_new_items_ring_once_in_a_while(client):
    """Anyone with a sandbox can make items wait, and the phone belongs to the operator."""
    sent: list[str] = []
    bell = notify.Bell(sent.append)
    waiting(client, "one")
    bell.look(server.store, now=0)
    waiting(client, "two")
    bell.look(server.store, now=notify.EVERY)
    assert len(sent) == 1
    # What came meanwhile is told once the pause is over.
    bell.look(server.store, now=notify.PAUSE)
    assert len(sent) == 2
