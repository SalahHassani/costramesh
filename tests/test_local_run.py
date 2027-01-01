"""M89: one command, errors with a next step, and a backup age people can see."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_connect import room

import local_run
from core.local_db import local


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


def test_a_started_process_is_known_where_there_is_no_proc(monkeypatch, tmp_path):
    """macOS has no /proc, and there `stop` found nothing to stop."""
    words = [sys.executable, "-c", "import time; time.sleep(60)"]
    monkeypatch.setattr(local_run, "HOME", tmp_path)
    monkeypatch.setattr(local_run, "command", lambda name: words)
    read = Path.read_bytes

    def without_proc(path):
        if str(path).startswith("/proc/"):
            raise FileNotFoundError(path)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", without_proc)
    process = subprocess.Popen(words)
    try:
        (tmp_path / "server.pid").write_text(str(process.pid))
        assert local_run.running("server") == process.pid
    finally:
        process.kill()
        process.wait()


def test_the_start_script_needs_no_tool_that_macos_lacks():
    script = (Path(__file__).resolve().parents[1] / "costra").read_text()
    assert "sha256sum" not in script


@pytest.mark.parametrize(
    "words,blocks",
    [
        (None, False),  # A server that was killed, or the power went off.
        (["sleep", "60"], False),  # Its number belongs to another program now.
        ([sys.executable, "-c", "import time; time.sleep(60)"], True),
    ],
)
def test_only_a_running_program_keeps_the_database_open(tmp_path, words, blocks):
    """`./costra update` refuses while the database runs, and dead programs kept it so."""
    data = tmp_path / "postgres"
    with local(data, fresh=True):
        pass
    process = subprocess.Popen(words or ["true"])
    if not words:
        process.wait()
    try:
        (data / ".handle_pids.json").write_text(json.dumps([process.pid]))
        with local(data):
            pass
        assert (data / "postmaster.pid").exists() == blocks
    finally:
        process.kill()
        process.wait()
        (data / ".handle_pids.json").write_text("[]")
        with local(data):
            pass


def test_a_failed_start_says_the_reason_of_this_start(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(local_run, "HOME", tmp_path)
    monkeypatch.setattr(local_run, "LOG", tmp_path / "costra.log")
    monkeypatch.setattr(local_run, "ready", lambda: False)
    (tmp_path / "costra.log").write_text("ValueError: an older problem\n")
    says = "print('Traceback'); print('RuntimeError: Newer database schema.')"
    monkeypatch.setattr(local_run, "command", lambda name: [sys.executable, "-c", says])
    assert local_run.main(["start"]) == 1
    said = capsys.readouterr().err
    assert "Newer database schema." in said
    assert "older problem" not in said


def test_an_update_of_a_copy_with_own_commits_says_so(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def git(*words):
        done = ["git", "-C", str(tmp_path), "-c", "user.name=t"]
        done += ["-c", "user.email=t@example.com", *words]
        return subprocess.run(
            done, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "start")
    git("checkout", "-q", "-b", "next")
    git("commit", "-q", "--allow-empty", "-m", "new version")
    git("checkout", "-q", "main")
    git("commit", "-q", "--allow-empty", "-m", "my own change")
    monkeypatch.setattr(local_run, "ROOT", tmp_path)
    assert local_run.main(["update", "next"]) == 1
    said = capsys.readouterr().err
    assert "commits of its own" in said
    assert "internet" not in said
