"""One test for each finding of the security review. The names are those of the report."""

import json
import re
from pathlib import Path

import psycopg
import pytest
from gateway_worker import connect
from office_team import mission
from old_schema import back_to
from test_membership import create, key_join

import doctor
import server
from examples import attack_surface
from security import access_control as acl
from security import events as security

HOME = Path(server.__file__).parent


def kinds(client, session):
    return [
        (item["kind"], item["actor"], item["subject"])
        for item in client.get("/security/events", headers=session).json()
    ]


def test_s1_no_page_runs_script_from_elsewhere(client):
    for page in ("/docs", "/redoc"):
        assert client.get(page).status_code == 404
    for page in ("/", "/release"):
        answer = client.get(page)
        policy = answer.headers["content-security-policy"]
        assert "script-src 'self';" in policy and "unsafe-eval" not in policy
        # The policy would break a page that still had script in it.
        assert not re.search(r"<script>|\son\w+=", answer.text)
        for source in re.findall(r'<script src="([^"]+)"', answer.text):
            assert source.startswith("/") and client.get(source).status_code == 200


def test_s2_the_owner_token_is_not_in_the_database(client):
    room = create(client)
    with server.store.owner() as db:
        (stored,) = db.execute(
            "select owner from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()
    assert stored == acl.owner_digest(room["owner"]) and room["owner"] not in stored
    order = {"sandbox_id": room["sandbox_id"], "action": "extend"}
    # A digest that leaked with a backup opens nothing.
    for wrong in (stored, "", "x"):
        assert client.post("/admin", json={**order, "owner": wrong}).status_code == 404
    assert client.post("/admin", json={**order, "owner": room["owner"]}).is_success


def test_s2_existing_owner_tokens_keep_working(client):
    room = create(client)
    with server.store.owner() as db:
        back_to(db, 31)
        db.execute("update rooms set owner='token of last year'")
    server.store.setup(server.store.owner_url)
    order = {"sandbox_id": room["sandbox_id"], "action": "extend"}
    assert client.post(
        "/admin", json={**order, "owner": "token of last year"}
    ).is_success


def test_s3_a_new_key_does_not_revive_worker_keys_of_the_old_one(client):
    room = create(client)
    with client.websocket_connect("/stream") as first:
        boss = key_join(first, room, "Owner", room["api_key"], True)[0]
        owner = {**boss, "X-Owner": room["owner"]}
        member = {"name": "Eve", "role": "coordinator", "human": True}
        key = client.post("/keys", json=member, headers=owner).json()["api_key"]
        with client.websocket_connect("/stream") as second:
            eve = key_join(second, room, "Eve", key, True)[0]
            mission(client, eve)
            aid, worker = connect(client, eve, "Helper")
            assert worker.register().is_success
            assert client.post(
                "/keys/revoke", json={"name": "Eve"}, headers=owner
            ).is_success
            assert client.get("/messages", headers=eve).status_code == 401
            assert worker.register().status_code == 401
        # The person gets a new key. What the thief of the old one made stays closed.
        assert client.post("/keys", json=member, headers=owner).is_success
        assert worker.register().status_code == 401
        assert ("worker.key_revoked", "Owner", aid) in kinds(client, boss)


def test_s4_another_site_changes_nothing(client):
    before = {"Origin": "https://evil.example"}
    for origin in (before, {"Origin": "null"}, {"Origin": "http://testserver.evil"}):
        assert client.post("/sandboxes", headers=origin).status_code == 403
    assert client.get("/ready", headers=before).is_success
    assert client.post("/sandboxes", headers={"Origin": "http://testserver"}).is_success
    assert client.post("/sandboxes").is_success  # A program names no origin.


def test_s5_strangers_do_not_create_sandboxes(client, monkeypatch):
    monkeypatch.setenv("MESH_CREATION_CODE", "let me in")
    assert client.post("/sandboxes").status_code == 403
    wrong = client.post("/sandboxes", headers={"X-Creation-Code": "let me"})
    assert wrong.status_code == 403
    assert client.post(
        "/sandboxes", headers={"X-Creation-Code": "let me in"}
    ).is_success
    public = {"MESH_BROWSER_ORIGINS": "https://mesh.example"}
    assert [found.code for found in doctor.configuration(public)] == ["creation"]
    assert not list(doctor.configuration({**public, "MESH_CREATION_CODE": "x"}))


def test_s6_records_name_keys_and_refusals_without_their_values(client):
    room = create(client)
    with client.websocket_connect("/stream") as stream:
        boss = key_join(stream, room, "Owner", room["api_key"], True)[0]
        owner = {**boss, "X-Owner": room["owner"]}
        seen = {"name": "Watcher", "role": "observer", "human": True}
        key = client.post("/keys", json=seen, headers=owner).json()["api_key"]
        with client.websocket_connect("/stream") as second:
            watcher = key_join(second, room, "Watcher", key, True)[0]
            assert client.get("/security/events", headers=watcher).status_code == 403
        with client.websocket_connect("/stream") as thief:
            thief.send_json(
                {
                    "sandbox_id": room["sandbox_id"],
                    "name": "Owner",
                    "human": True,
                    "api_key": "cm_guess",
                }
            )
            with pytest.raises(Exception, match=r"1008|"):
                thief.receive_json()
        client.post(
            "/admin",
            json={"sandbox_id": room["sandbox_id"], "owner": "no", "action": "close"},
        )
        found = kinds(client, boss)
        assert ("member.key_issued", "Owner", "Owner") in found
        assert ("member.key_issued", "Owner", "Watcher") in found
        assert ("access.refused", "Watcher", "mission.manage") in found
        assert ("access.refused", "Owner", "join") in found
        assert ("access.refused", "", "owner") in found
        text = json.dumps(client.get("/security/events", headers=boss).json())
        for value in (room["owner"], room["api_key"], key, "cm_guess"):
            assert value not in text
        only = client.get("/security/events?refused=true", headers=boss).json()
        assert only and all(item["refused"] for item in only)


def test_s6_a_flood_of_refusals_does_not_fill_the_database(client):
    room = create(client)
    order = {"sandbox_id": room["sandbox_id"], "owner": "no", "action": "close"}
    for _ in range(security.FLOOD + 15):
        assert client.post("/admin", json=order).status_code == 404
    with server.store.owner() as db:
        (count,) = db.execute(
            "select count(*) from security_events where refused"
        ).fetchone()
    assert count == security.FLOOD


@pytest.mark.parametrize("table", ["security_events", "audit"])
def test_s6_records_cannot_be_changed_but_leave_with_their_sandbox(client, table):
    room = create(client)
    for change in (f"delete from {table}", f"update {table} set actor='nobody'"):
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            server.store.owner() as db,
        ):
            db.execute(change)
    order = {"sandbox_id": room["sandbox_id"], "owner": room["owner"]}
    assert client.post("/admin", json={**order, "action": "close"}).is_success
    with server.store.owner() as db:
        assert db.execute(f"select count(*) from {table}").fetchone() == (0,)


def test_s7_files_that_other_programs_run_are_marked():
    from missions import workspaces

    for path in (
        ".claude/settings.json",
        "web/.vscode/tasks.json",
        ".github/workflows/x.yml",
    ):
        assert workspaces.runs_by_itself(path)
    assert not workspaces.runs_by_itself("src/claude.py")


def test_the_list_of_addresses_is_current():
    assert attack_surface.TARGET.read_text() == (
        attack_surface.HEAD + attack_surface.table()
    ), "Run python -m examples.attack_surface and read what is new."
