"""Secrets from files, backup of a database server, and the operator's check."""

import ast
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from old_schema import make_old

import doctor
import recovery
import schema
import server
from core import secret_files
from core.local_db import local
from security import audit_chain, vault


def codes(findings, level="problem"):
    return {f.code for f in findings if f.level == level}


def test_secrets_come_from_files_and_errors_do_not_show_them(tmp_path):
    place = tmp_path / "url"
    place.write_text("postgresql://mesh:hidden-value@db/mesh\n")
    environment = {"DATABASE_URL_FILE": str(place), "UNRELATED_FILE": "/nowhere"}
    secret_files.load(environment)
    assert environment == {
        "DATABASE_URL": "postgresql://mesh:hidden-value@db/mesh",
        "UNRELATED_FILE": "/nowhere",
    }
    secret_files.load(environment)
    environment["DATABASE_URL_FILE"] = str(place)
    with pytest.raises(RuntimeError, match="not both") as error:
        secret_files.load(environment)
    assert "hidden" not in str(error.value)
    for content in (b"", b" \n", b"\xff\xfe", b"a\0b", b"x" * (secret_files.LIMIT + 9)):
        place.write_bytes(content)
        with pytest.raises(RuntimeError, match="MESH_VAULT_KEY_FILE"):
            secret_files.load({"MESH_VAULT_KEY_FILE": str(place)})
    with pytest.raises(RuntimeError, match="Cannot read"):
        secret_files.load({"MESH_VAULT_KEY_FILE": str(tmp_path / "missing")})
    place.write_text("tool-key")
    servers = {"docs": {"url": "https://docs.example", "token_env": "DOCS_TOKEN"}}
    tools = {"MESH_MCP_SERVERS": json.dumps(servers), "DOCS_TOKEN_FILE": str(place)}
    secret_files.load(tools)
    assert tools["DOCS_TOKEN"] == "tool-key"


def test_password_is_not_an_argument_of_the_database_programs(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(
        recovery.subprocess, "run", lambda command, **rest: seen.update(rest, c=command)
    )
    recovery.client("pg_dump", "postgresql://mesh:hidden-value@db/mesh", "--file", "x")
    assert "hidden-value" not in " ".join(map(str, seen["c"]))
    assert seen["env"]["PGPASSWORD"] == "hidden-value"
    assert "host=db" in " ".join(map(str, seen["c"]))


def test_marks_of_newer_servers_are_left_out_of_definitions_only():
    line = (
        b"ALTER TABLE ONLY public.agents ALTER COLUMN room SET (pg_attver=27648776);\n"
    )
    other = b"ALTER TABLE ONLY public.agents ALTER COLUMN room SET (n_distinct=5);\n"
    assert recovery.INTERNAL.sub(b"", b"a;\n" + line + other) == b"a;\n" + other


def test_a_server_database_is_restored_only_when_empty(client, tmp_path):
    client.post("/sandboxes").raise_for_status()
    before = recovery.backup(server.store.owner_url, tmp_path / "archive")
    with pytest.raises(ValueError, match="not empty"):
        recovery.restore_server(tmp_path / "archive", server.store.owner_url)
    with local(tmp_path / "other", fresh=True) as url:
        report = recovery.restore_server(tmp_path / "archive", url)
        assert report["verified"] == before
        with psycopg.connect(url) as db:
            assert db.execute("select count(*) from rooms").fetchone() == (1,)


def test_rotation_keeps_proven_backups_and_foreign_files(client, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    for name in ("20250101T000000Z", "20250102T000000Z", "before-upgrade"):
        (folder / name).mkdir()
    (folder / "20250103T000000Z.unfinished").mkdir()
    made = recovery.rotate(server.store.owner_url, folder, keep=2)
    names = {p.name for p in folder.iterdir()} - {".lock"}
    assert names == {"20250102T000000Z", "before-upgrade", made.name}
    assert (made / "manifest.json").is_file()

    def broken(_place):
        raise ValueError("Restored data differs from snapshot")

    monkeypatch.setattr(recovery, "verify", broken)
    monkeypatch.setattr(recovery, "DATED", "%Y%m%dT%H%M%S9Z")
    with pytest.raises(ValueError, match="differs"):
        recovery.rotate(server.store.owner_url, folder, keep=1)
    # A backup that cannot be restored never replaces one that can.
    assert {p.name for p in folder.iterdir()} - {".lock"} == names


def test_configuration_problems():
    def found(**environment):
        return codes(doctor.configuration(environment))

    assert found(DATABASE_URL="postgresql://postgres:local-demo@db/postgres") == {
        "database-password"
    }
    assert found(DATABASE_URL="postgresql://mesh:short@db/mesh") == {
        "database-password"
    }
    assert not found(
        DATABASE_URL="postgresql://mesh:0123456789abcdef0123@db/mesh",
        MESH_BROWSER_ORIGINS="https://mesh.example,http://localhost:8787",
    )
    assert found(MESH_BROWSER_ORIGINS="http://mesh.example") == {"origins"}
    assert found(MESH_BROWSER_ORIGINS="mesh.example/path") == {"origins"}


def test_database_problems(client, monkeypatch):
    url = server.store.owner_url
    # The client fixture has a worker of its own, which this test replaces.
    monkeypatch.setattr(doctor.worker_status, "capacity", lambda _: {"ready": True})
    assert codes(doctor.database(url)) == set()
    monkeypatch.setattr(doctor.worker_status, "capacity", lambda _: {"ready": False})
    assert codes(doctor.database(url)) == {"workers"}
    monkeypatch.setattr(doctor.worker_status, "capacity", lambda _: {"ready": True})
    room = client.post("/sandboxes", json={"security": "key"}).json()
    monkeypatch.setenv("MESH_VAULT_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
    with server.store.owner() as db:
        number = db.execute(
            "select id from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()[0]
        db.execute("insert into installations values(%s,'hosted',1)", (number,))
        vault.SecretStore().save(db, number, "not-a-real-key")
    assert codes(doctor.database(url)) == set()
    monkeypatch.setenv("MESH_VAULT_KEY", "MTEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
    found = list(doctor.database(url))
    assert codes(found) == {"vault-key"}
    assert "not-a-real-key" not in str(found)
    monkeypatch.setenv("MESH_VAULT_KEY", "short")
    assert codes(doctor.database(url)) == {"vault-key"}
    monkeypatch.setattr(doctor.schema, "VERSION", schema.VERSION + 1)
    assert codes(doctor.database(url)) == {"schema"}
    with server.store.owner() as db:
        db.execute("create table mesh_restore_pending(started timestamptz)")
    try:
        assert codes(doctor.database(url)) == {"restore"}
    finally:
        with server.store.owner() as db:
            db.execute("drop table mesh_restore_pending")
    found = list(doctor.database("postgresql://mesh:hidden-value@127.0.0.1:1/mesh"))
    assert codes(found) == {"database"} and "hidden" not in str(found)


def test_the_watch_over_audit_records_is_watched(client):
    room = client.post("/sandboxes", json={"security": "key"}).json()
    with server.store.owner() as db:
        number = db.execute(
            "select id from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()[0]
        server.planning.event(db, number, None, "Owner", "mission.revised")
        make_old(db)
        assert codes(doctor.audit(db)) == {"audit-late"}
        audit_chain.checkpoint(db, number, None)
        # Moving the time was a manipulation, and nothing signs the checkpoint.
        found = list(doctor.audit(db))
        assert codes(found) == {"audit"} and codes(found, "notice") == {"audit-key"}


def test_backup_age_and_space(tmp_path, monkeypatch):
    assert codes(doctor.backups(tmp_path / "missing", 26)) == {"backup"}
    old = datetime.now(UTC) - timedelta(hours=30)
    (tmp_path / old.strftime(recovery.DATED)).mkdir()
    monkeypatch.setattr(
        doctor.shutil, "disk_usage", lambda _: SimpleNamespace(total=100, free=50)
    )
    assert codes(doctor.backups(tmp_path, 26)) == {"backup"}
    assert codes(doctor.backups(tmp_path, 31)) == set()
    monkeypatch.setattr(
        doctor.shutil, "disk_usage", lambda _: SimpleNamespace(total=100, free=5)
    )
    assert codes(doctor.backups(tmp_path, 31)) == {"disk"}


def test_alerts_come_once_after_two_checks_and_say_when_it_is_over():
    watch = doctor.Watch()
    bad = [doctor.problem("disk", "Full."), doctor.notice("unclear", "2 runs")]
    assert watch.see(bad) == []
    assert watch.see(bad) == ["Problem (disk): Full."]
    assert watch.see(bad) == []
    assert watch.see([]) == ["Over (disk): Full."]
    assert watch.see(bad) == watch.see([]) == []


def test_every_module_of_the_programs_is_in_the_image():
    """The image copies packages whole and the files at the top by name, so a new one is
    easily forgotten."""
    root = Path(__file__).resolve().parents[1]
    dockerfile = (root / "Dockerfile").read_text()
    copied = set(dockerfile.split())
    allowed = set((root / ".dockerignore").read_text().split())
    waiting = ["server", "worker_service", "recovery", "doctor", "lifecycle"]
    seen = set()
    while waiting:
        name = waiting.pop()
        module = root / f"{name.replace('.', '/')}.py"
        if name in seen or not module.is_file():
            continue
        seen.add(name)
        if package := name.rpartition(".")[0]:
            assert f"COPY {package} {package}" in dockerfile, package
            assert f"!{package}/**" in allowed, package
        else:
            assert module.name in copied and "!" + module.name in allowed, module.name
        for node in ast.walk(ast.parse(module.read_text())):
            if isinstance(node, ast.Import):
                waiting += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                waiting += [node.module]
                waiting += [f"{node.module}.{alias.name}" for alias in node.names]
    # The walk really went through the packages.
    assert {"server", "core.hooks", "agents.agent_runs", "missions.planning"} <= seen


def test_certificate_must_have_time_left(monkeypatch):
    class Secured:
        def __init__(self, left):
            now = time.time()
            self.dates = {"notBefore": now - 100 + left, "notAfter": now + left}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def getpeercert(self):
            return self.dates

    monkeypatch.setattr(doctor.ssl, "cert_time_to_seconds", lambda value: value)
    monkeypatch.setattr(doctor.socket, "create_connection", lambda *_, **__: Secured(1))
    for left, expected in ((50, set()), (10, {"certificate"})):
        context = SimpleNamespace(wrap_socket=lambda *_, left=left, **__: Secured(left))
        assert codes(doctor.certificate("mesh.test", 443, context)) == expected
