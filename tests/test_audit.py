"""Records of what happened: nobody rewrites them, and a change behind our back is seen."""

import gzip
import json
import os
from base64 import b64encode

import psycopg
import pytest
from gateway_worker import connect
from office_team import events, mission, owner, task
from old_schema import upgrade
from test_membership import create, key_join

import audit_chain
import server


@pytest.fixture
def desk(client, tmp_path, monkeypatch):
    monkeypatch.setenv("MESH_AUDIT_DIR", str(tmp_path / "copies"))
    # The round of the running application must not come between.
    monkeypatch.setattr(server.notary, "run", lambda connect: None)
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        task(client, headers, "one")
        yield client, headers, room, tmp_path / "copies"


def state(desk):
    return desk[0].get("/audit/integrity", headers=desk[1]).raise_for_status().json()


def round_():
    return audit_chain.round_(server.store.connect)


def attack(statement, table="work_events"):
    """What somebody with full control of the database can do."""
    with server.store.connect() as db:
        db.execute(f"alter table {table} disable trigger user")
        db.execute(statement)
        db.execute(f"alter table {table} enable trigger user")


@pytest.mark.parametrize(
    "table", ["work_events", "security_events", "audit", "audit_checkpoints"]
)
@pytest.mark.parametrize("change", ["update {} set room=room", "delete from {}"])
def test_the_database_refuses_to_change_records(desk, table, change):
    round_()
    with (
        server.store.connect() as db,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        db.execute(change.format(table))


@pytest.mark.parametrize(
    ("statement", "table", "stream"),
    [
        ("update work_events set payload='{\"revision\":9}' where kind='task.created'", "work_events", "events"),
        ("update work_events set actor='Somebody' where kind='task.created'", "work_events", "events"),
        ("delete from work_events where kind='mission.revised'", "work_events", "events"),
        ("update audit set action='nothing' where id=(select min(id) from audit)", "audit", "changes"),
        ("delete from security_events where id=(select min(id) from security_events)", "security_events", "security"),
    ],
)  # fmt: skip
def test_a_change_in_the_database_is_visible(desk, statement, table, stream):
    task(desk[0], desk[1], "two")
    assert state(desk)["intact"]
    attack(statement, table)
    found = state(desk)
    assert not found["intact"]
    assert {item["stream"] for item in found["problems"]} == {stream}


REWRITE = """do $$ declare r work_events; last text := ''; begin
 update work_events set actor='Somebody' where kind='task.created';
 for r in select * from work_events order by cursor loop
  last := encode(sha256(convert_to(last||audit_text(r),'UTF8')),'hex');
  update work_events set hash=last where room=r.room and cursor=r.cursor;
 end loop; end $$"""


def test_a_complete_new_chain_does_not_fit_the_checkpoint(desk):
    client, headers, _, copies = desk
    round_()
    attack(REWRITE)
    found = state(desk)
    assert [item["problem"] for item in found["problems"]] == ["missing"]
    # Without the checkpoint the database alone looks right. The copy still tells.
    attack("delete from audit_checkpoints", "audit_checkpoints")
    assert state(desk)["intact"]
    with server.store.connect() as db:
        assert audit_chain.compare(db, copies)[0]["streams"] == ["events"]
    # The watch goes on afterwards, and the next statement names what happened.
    task(client, headers, "two")
    round_()
    assert state(desk)["checkpoint"]["signed"]


def test_the_next_checkpoint_admits_what_it_found_once(desk):
    client, headers, _, _ = desk
    round_()
    attack("delete from work_events where cursor=(select max(cursor) from work_events)")
    first, second = round_(), round_()
    assert first[0]["broken"] and not second
    task(client, headers, "two")
    assert not round_()[0]["broken"]
    found = client.get("/security/events", headers=headers).json()
    assert [e["kind"] for e in found].count("audit.broken") == 1


def test_checkpoints_are_signed_copied_and_checked_without_a_database(desk, tmp_path):
    client, headers, _, copies = desk
    key = audit_chain.public(audit_chain.private_key(create=True))
    assert (tmp_path / "nested" / "audit.key").stat().st_mode & 0o777 == 0o600
    assert round_()[0]["copy"] and not round_(), "without news there is nothing to sign"
    task(client, headers, "two")
    round_()
    found = audit_chain.check(copies, key)
    assert [item["problems"] for item in found] == [[], []]
    assert state(desk)["checkpoint"]["covers_all"]
    other = b64encode(b"k" * 32).decode()
    assert "signature" in audit_chain.check(copies, other)[0]["problems"][0]

    last = max(copies.rglob("*.gz"))
    good = gzip.decompress(last.read_bytes()).decode()
    last.write_bytes(
        gzip.compress(good.replace("task.created", "task.deleted").encode())
    )
    assert "does not fit" in audit_chain.check(copies, key)[-1]["problems"][0]
    last.write_bytes(gzip.compress("".join(good.splitlines(True)[:-1]).encode()))
    assert "do not lead" in audit_chain.check(copies, key)[-1]["problems"][0]
    last.write_bytes(gzip.compress(good.encode()))
    min(copies.rglob("*.gz")).unlink()
    assert "missing" in audit_chain.check(copies, key)[-1]["problems"][0]


def test_an_emptied_folder_gets_everything_again(desk):
    client, headers, _, copies = desk
    round_()
    for path in copies.rglob("*.gz"):
        path.unlink()
    task(client, headers, "two")
    round_()
    (only,) = audit_chain.check(copies)
    assert only["problems"] == [] and only["after"] == audit_chain.start()


def test_a_full_disk_stops_no_checkpoint(desk, monkeypatch):
    client, headers, _, copies = desk

    def full(path, content):
        raise OSError

    with monkeypatch.context() as broken:
        broken.setattr(audit_chain, "write", full)
        assert round_()[0]["copy"] is None
    task(client, headers, "two")
    round_()
    assert audit_chain.check(copies)[0]["problems"] == []


def test_a_server_without_a_key_makes_plain_checkpoints(desk, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "somewhere")
    round_()
    found = state(desk)
    assert found["intact"] and not found["checkpoint"]["signed"]
    monkeypatch.setenv("MESH_AUDIT_KEY", "short")
    with pytest.raises(ValueError, match="32 bytes"):
        audit_chain.private_key()


def test_credentials_do_not_get_into_events(desk):
    client, headers, _, _ = desk
    with server.store.connect() as db:
        room = db.execute("select id from rooms").fetchone()[0]
        secret = "ghp_" + "a1B2" * 9
        server.planning.event(
            db, room, "one", "Owner", "task.note", reason=f"key {secret}"
        )
    (event,) = events(client, headers, "task.note")
    assert event["payload"]["reason"] == "key [redacted]"


def test_the_details_of_an_event_can_be_erased(desk):
    client, headers, room, copies = desk
    with server.store.connect() as db:
        rid = db.execute("select id from rooms").fetchone()[0]
        server.planning.event(db, rid, "one", "Owner", "task.note", reason="Dana Doe")
    round_()
    (event,) = events(client, headers, "task.note")
    path, body = f"/audit/events/{event['cursor']}/erase", {"reason": "Personal data"}
    assert client.post(path, headers=headers, json=body).status_code == 403
    allowed = {**headers, "X-Owner": room["owner"]}
    answer = client.post(path, headers=allowed, json=body).raise_for_status().json()
    assert answer["copies"] == 1
    assert client.post(path, headers=allowed, json=body).status_code == 404
    assert (
        client.post("/audit/events/x/erase", headers=allowed, json=body).status_code
        == 404
    )
    assert events(client, headers, "task.note")[0]["payload"] == {"erased": True}
    stored = b"".join(gzip.decompress(p.read_bytes()) for p in copies.rglob("*.gz"))
    assert b"Dana" not in stored
    assert audit_chain.check(copies)[0]["problems"] == []
    found = state(desk)
    assert found["intact"] and found["erased"] == 1
    # The same change without the record of it is a manipulation.
    attack(
        "update work_events set payload='{\"erased\":true}' where kind='task.created'"
    )
    assert state(desk)["problems"][0]["problem"] == "erased without a record"


def test_an_export_can_be_checked_by_somebody_else(desk, tmp_path):
    client, headers, room, _ = desk
    round_()
    task(client, headers, "two")
    answer = client.get("/audit/export", headers=headers).raise_for_status()
    path = tmp_path / "export.jsonl.gz"
    path.write_bytes(answer.content)
    (found,) = audit_chain.check(path)
    assert found["problems"] == [] and found["records"] > 5
    with client.websocket_connect("/stream") as ws:
        member = client.post(
            "/invites", headers=headers, json={"name": "Guest", "role": "member"}
        )
        if member.status_code == 200:
            guest = key_join(ws, room, "Guest", member.json()["api_key"], True)[0]
            assert client.get("/audit/export", headers=guest).status_code == 403


def test_other_sandboxes_and_workers_see_nothing(desk):
    client, headers, _, _ = desk
    _, worker = connect(client, headers, "Builder")
    worker.register().raise_for_status()
    key = {"Authorization": "Bearer " + worker.token}
    for path in ("integrity", "export", "timeline", "events", "tasks/one", "report"):
        assert client.get("/audit/" + path, headers=key).status_code == 401
    other = create(client)
    with client.websocket_connect("/stream") as ws:
        stranger = owner(ws, other)
        found = client.get("/audit/events", headers=stranger)
        assert found.status_code != 200 or not found.json()["events"]
        assert client.get("/audit/tasks/one", headers=stranger).status_code == 404


def test_copies_of_a_removed_sandbox_go_after_the_chosen_time(desk, monkeypatch):
    _, _, _, copies = desk
    round_()
    monkeypatch.setenv("MESH_AUDIT_KEEP_DAYS", "10")
    with server.store.connect() as db:
        server.schema.remove_rooms(db, "true")
    round_()
    assert list(copies.rglob("*.gz")), "a new copy stays"
    for path in copies.rglob("*.gz"):
        os.utime(path, (1, 1))
    round_()
    assert not list(copies.rglob("*"))
    monkeypatch.setenv("MESH_AUDIT_KEEP_DAYS", "soon")
    with pytest.raises(ValueError):
        audit_chain.settings()


def test_older_records_are_linked_at_the_upgrade(desk):
    before = state(desk)["streams"]
    upgrade(server.store, 35)
    after = state(desk)
    assert after["intact"] and after["streams"] == before
    task(desk[0], desk[1], "two")
    assert state(desk)["intact"]


def test_the_canonical_text_is_the_one_in_the_guide(desk):
    """hash = SHA256(previous hash + text), which anybody can calculate."""
    with server.store.connect() as db:
        last = ""
        for text, stored in db.execute(
            "select audit_text(e),hash from work_events e order by cursor"
        ):
            last = audit_chain.link(last, text)
            assert last == stored
            assert json.loads(text)["kind"]
