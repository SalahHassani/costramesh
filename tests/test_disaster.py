"""After the loss of a server: sealed backups, and what must not come back."""

import pytest
from gateway_worker import connect
from office_team import mission, start, task
from test_membership import create, key_join

import recovery
import server
from core import sealing
from core.local_db import local


def test_only_the_private_key_opens_a_sealed_backup(client, tmp_path, capsys):
    client.post("/sandboxes", json={"security": "key"}).raise_for_status()
    public = sealing.recipient(sealing.make_key(tmp_path / "key"))
    assert (tmp_path / "key").stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        sealing.make_key(tmp_path / "key")
    made = recovery.rotate(server.store.url, tmp_path / "backups", 3, public)
    assert {place.name for place in made.iterdir()} == {
        "database.sealed",
        "manifest.json",
    }
    # Nothing readable is left, and the list of contents has only counts and digests.
    assert b"PGDMP" not in (made / "database.sealed").read_bytes()
    with pytest.raises(ValueError, match="--key"):
        recovery.verify(made)
    sealing.make_key(tmp_path / "other")
    with pytest.raises(ValueError, match="does not open"):
        recovery.verify(made, sealing.private(tmp_path / "other"))
    key = sealing.private(tmp_path / "key")
    assert recovery.verify(made, key)["verified"]["all"]["tables"]["rooms"]["rows"] == 1


@pytest.mark.parametrize("size", [0, 1, sealing.PART, 2 * sealing.PART + 5])
def test_a_changed_part_a_missing_end_or_another_order_is_noticed(tmp_path, size):
    plain, sealed = tmp_path / "plain", tmp_path / "sealed"
    plain.write_bytes(bytes(index % 251 for index in range(size)))
    public = sealing.recipient(sealing.make_key(tmp_path / "key"))
    key = sealing.private(tmp_path / "key")
    sealing.seal(plain, sealed, public)
    sealing.unseal(sealed, tmp_path / "again", key)
    assert (tmp_path / "again").read_bytes() == plain.read_bytes()
    whole = sealed.read_bytes()
    head, part = len(sealing.MAGIC) + 32, sealing.PART + 16
    wrong = [
        whole[:-1] + bytes([whole[-1] ^ 1]),
        whole[: head + part] if size > sealing.PART else whole[:-1],
        whole[:40] + bytes([whole[40] ^ 1]) + whole[41:],
        b"something else",
    ]
    if size > 2 * sealing.PART:
        body = whole[head:]
        wrong.append(
            whole[:head] + body[part : 2 * part] + body[:part] + body[2 * part :]
        )
    for number, data in enumerate(wrong):
        sealed.write_bytes(data)
        with pytest.raises(ValueError):
            sealing.unseal(sealed, tmp_path / f"no{number}", key)


def test_revoked_keys_stay_dead_and_the_owner_comes_back(client, tmp_path):
    room = create(client)
    with client.websocket_connect("/stream") as page:
        boss = key_join(page, room, "Owner", room["api_key"], True)[0]
        owner = {**boss, "X-Owner": room["owner"]}
        member = {"name": "Eve", "role": "worker", "human": True}
        eve = client.post("/keys", json=member, headers=owner).json()["api_key"]
        mission(client, boss)
        aid, worker = connect(client, boss, "Builder")
        task(client, boss, "build", aid)
        start(client, boss, "build", allow_provider=True)
        worker.register().raise_for_status()
        job = worker.claim()
        kept = client.post(
            "/files", headers={**boss, "X-Filename": "plan.txt"}, content=b"the plan"
        ).json()
        recovery.backup(server.store.url, tmp_path / "backup")
        # Only the lost server knows about this.
        client.post(
            "/keys/revoke", json={"name": "Eve"}, headers=owner
        ).raise_for_status()
    with local(tmp_path / "new", fresh=True) as url:
        report = recovery.restore_server(tmp_path / "backup", url)
        assert report["suspended_members"] == 2
        before, server.store.url = server.store.url, url
        server.store.close_idle()
        try:
            server.processes.beat(server.store.connect)
            for name, key in (("Eve", eve), ("Owner", room["api_key"])):
                with client.websocket_connect("/stream") as page:
                    page.send_json(
                        {
                            "sandbox_id": room["sandbox_id"],
                            "name": name,
                            "human": True,
                            "api_key": key,
                        }
                    )
                    assert page.receive()["code"] == 1008
            assert worker.register().status_code == 401
            order = {"sandbox_id": room["sandbox_id"], "action": "recover"}
            order["name"] = "Owner"
            wrong = client.post("/admin", json={**order, "owner": "guess"})
            assert wrong.status_code == 404
            found = client.post("/admin", json={**order, "owner": room["owner"]}).json()
            with client.websocket_connect("/stream") as page:
                boss = key_join(page, room, "Owner", found["api_key"], True)[0]
                # The unfinished mission can go on, and the files are the same.
                (run,) = client.get("/runtime/runs", headers=boss).json()
                assert run["id"] == job["run"] and run["state"] == "cancelled"
                file = client.get(f"/files/{kept['id']}/1", headers=boss)
                assert file.content == b"the plan"
                aid, again = connect(client, boss, "Second builder")
                assert again.register().is_success
                kinds = {
                    item["kind"]
                    for item in client.get("/security/events", headers=boss).json()
                }
                assert {"sandbox.restored", "member.key_revoked"} <= kinds
        finally:
            server.store.close_idle()
            server.store.url = before


def test_an_operator_may_keep_members(client, tmp_path):
    client.post("/sandboxes", json={"security": "key"}).raise_for_status()
    recovery.backup(server.store.url, tmp_path / "backup")
    report = recovery.restore(tmp_path / "backup", tmp_path / "new", keep_members=True)
    assert report["suspended_members"] == 0
