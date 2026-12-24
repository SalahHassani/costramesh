"""M89: one command, errors with a next step, and a backup age people can see."""

import os

from test_connect import room

import local_run


def test_errors_say_what_to_do_next(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://elsewhere")
    assert local_run.main(["start"]) == 1
    assert "Next step:" in capsys.readouterr().err
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setattr(local_run, "DATA", tmp_path / "none")
    assert local_run.main(["backup"]) == 1
    assert "Next step:" in capsys.readouterr().err


def test_only_our_own_processes_are_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(local_run, "HOME", tmp_path)
    (tmp_path / "server.pid").write_text(str(os.getpid()))  # A reused number.
    assert local_run.running("server") is None


def test_members_see_how_old_the_newest_backup_is(client, monkeypatch, tmp_path):
    _made, headers = room(client)
    assert client.get("/backup-age").status_code in (401, 422)
    monkeypatch.setenv("MESH_BACKUPS", str(tmp_path / "backups"))
    assert client.get("/backup-age", headers=headers).json() == {
        "kept": True,
        "hours": None,
    }
    (tmp_path / "backups" / "20200101T000000Z").mkdir(parents=True)
    assert client.get("/backup-age", headers=headers).json()["hours"] > 24
