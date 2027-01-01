"""One command for CostraMesh on your own computer. Run it as ./costra.

It keeps the server and a daily backup running, and updates with a way back: if anything
fails, the earlier program and a copy of its database take over again."""

import argparse
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import warnings
from datetime import UTC, datetime
from pathlib import Path

import psutil  # type: ignore[import-untyped]

from core.local_db import local

# A plain SSH session has no runtime folder, and the database library says so each time.
warnings.filterwarnings("ignore", module="platformdirs")
ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv" / "bin" / "python"
DATA = Path(os.getenv("PG_LOCAL_DIR", ROOT / ".data" / "postgres")).resolve()
HOME = DATA.parent
BACKUPS = Path(os.getenv("MESH_BACKUPS", HOME / "backups")).resolve()
PORT = int(os.getenv("MESH_PORT", "8787"))
LOG = HOME / "costra.log"
KEEP = 7


class Stop(Exception):
    """What went wrong, and what to do next."""

    def __init__(self, what, next_step):
        super().__init__(what)
        self.next_step = next_step


def environment():
    return {
        "PYTHONWARNINGS": "ignore:XDG_RUNTIME_DIR",
        **os.environ,
        "PG_LOCAL_DIR": str(DATA),
        "MESH_BACKUPS": str(BACKUPS),
    }


def command(name):
    """The command line of a process we keep, by which we know it again."""
    if name == "server":
        return [
            *(str(PYTHON), "-m", "uvicorn", "server:app", "--host", "127.0.0.1"),
            *("--port", str(PORT), "--ws-max-size", "65536"),
        ]
    return [str(PYTHON), "-m", "local_run", "keep-backups"]


def running(name):
    """The process number, only if that process is still the one we started."""
    try:
        pid = int((HOME / f"{name}.pid").read_text())
        words = psutil.Process(pid).cmdline()
    except (OSError, ValueError, psutil.Error):
        return None
    # The program itself is not compared: macOS may name the Python behind .venv.
    wanted = command(name)[1:]
    return pid if words[1 : len(wanted) + 1] == wanted else None


def launch(name):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(LOG, "ab") as log:
        process = subprocess.Popen(
            command(name),
            cwd=ROOT,
            env=environment(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    (HOME / f"{name}.pid").write_text(str(process.pid))
    return process


def ready():
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{PORT}/ready", timeout=2
        ) as reply:
            return reply.status == 200
    except OSError:
        return False


def reason(written):
    """The last error of our own that this start wrote, to show it without the log."""
    with open(LOG, "rb") as log:
        log.seek(written)
        lines = log.read().decode(errors="replace").splitlines()
    said = [x for x in lines if x.startswith(("RuntimeError: ", "ValueError: "))]
    return f" It said: {said[-1].split(': ', 1)[1][:300]}" if said else ""


def start(wait=120):
    if running("server") and ready():
        print(f"CostraMesh already runs: http://127.0.0.1:{PORT}/")
    else:
        stop(quiet=True)
        if ready():
            raise Stop(
                f"Something else already answers on port {PORT}.",
                "Stop it, or choose another port: MESH_PORT=8788 ./costra start",
            )
        written = LOG.stat().st_size if LOG.is_file() else 0
        process = launch("server")
        until = time.monotonic() + wait
        while not ready():
            if process.poll() is not None or time.monotonic() > until:
                stop(quiet=True)
                raise Stop(
                    "The server did not start." + reason(written),
                    f"Read the end of {LOG}.",
                )
            time.sleep(0.5)
        print(f"CostraMesh runs: http://127.0.0.1:{PORT}/")
    if not running("backups"):
        launch("backups")


def stop(quiet=False):
    stopped = False
    for name in ("backups", "server"):
        pid = running(name)
        if pid:
            stopped = True
            os.kill(pid, signal.SIGTERM)
            for _ in range(300):
                if not running(name):
                    break
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                time.sleep(0.2)
            else:
                raise Stop(f"The {name} process does not end.", f"Run: kill {pid}")
        (HOME / f"{name}.pid").unlink(missing_ok=True)
    if not quiet:
        print("Stopped." if stopped else "CostraMesh was not running.")


def newest_backup():
    """Hours since the newest backup, or nothing."""
    import recovery

    found = recovery.dated(BACKUPS) if BACKUPS.is_dir() else []
    if not found:
        return None
    made = datetime.strptime(found[-1].name, recovery.DATED).replace(tzinfo=UTC)
    return (datetime.now(UTC) - made).total_seconds() / 3600


def backup():
    import recovery

    if not (DATA / "PG_VERSION").is_file():
        raise Stop("There is nothing to back up yet.", "Run ./costra start first.")
    with local(DATA) as url:
        made = recovery.rotate(url, BACKUPS, KEEP)
    print(f"Backup made and checked: {made}")
    return made


def keep_backups():
    """One backup a day, seven kept. A restart does not make an extra one."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        age = newest_backup()
        if age is None or age >= 24:
            try:
                backup()
            except Exception as error:  # noqa: BLE001 - the next hour may work.
                print(f"Backup failed: {type(error).__name__}")
        sys.stdout.flush()
        time.sleep(3600)


def restore(chosen):
    """Put a backup into a separate copy. What runs now is not touched."""
    import recovery

    found = recovery.dated(BACKUPS) if BACKUPS.is_dir() else []
    archive = Path(chosen).resolve() if chosen else (found[-1] if found else None)
    if not archive or not archive.is_dir():
        raise Stop("No backup was found.", "Run ./costra backup, or name its folder.")
    place = HOME / f"restored-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    place.mkdir(mode=0o700, parents=True)
    for key in ("vault.key", "audit.key"):
        if (HOME / key).is_file():
            shutil.copy2(HOME / key, place / key)
    recovery.restore(archive, place / "postgres")
    print(f"Restored {archive.name} into {place}.")
    print(
        "Member keys of the copy no longer work; owners get new ones with the owner token."
    )
    print(
        f"Next step: PG_LOCAL_DIR={place}/postgres MESH_BACKUPS={place}/backups "
        f"MESH_PORT={PORT + 1} ./costra start"
    )


def git(*words):
    done = subprocess.run(
        ["git", "-C", str(ROOT), *words],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise Stop(
            f"git {words[0]} failed: {done.stderr.strip()[:300]}",
            "Check your internet connection and the folder, then run ./costra update.",
        )
    return done.stdout.strip()


def install():
    text = (ROOT / "requirements.txt").read_bytes()
    done = subprocess.run(
        [str(PYTHON), "-m", "pip", "install", "-q", "-r", "requirements.txt"],
        cwd=ROOT,
        check=False,
    )
    if done.returncode:
        raise Stop(
            "The installation stopped.",
            "Check your internet connection, then run ./costra update.",
        )
    (ROOT / ".venv" / ".requirements").write_text(
        hashlib.sha256(text).hexdigest() + "\n"
    )


def copy_data(source, target):
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(
        source, target, symlinks=True, ignore=shutil.ignore_patterns(".s.PGSQL*")
    )


def update(ref):
    if git("status", "--porcelain", "--untracked-files=no"):
        raise Stop(
            "Files of the program were changed here.",
            "Save the changes elsewhere, then run: git checkout -- .",
        )
    before = git("rev-parse", "HEAD")
    if not ref:
        git("fetch", "-q", "origin")
        ref = "origin/main"
    target = git("rev-parse", "--verify", f"{ref}^{{commit}}")
    if (
        subprocess.run(
            ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", target, before],
            check=False,
        ).returncode
        == 0
    ):
        print("CostraMesh is up to date.")
        return
    if (
        subprocess.run(
            ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", before, target],
            check=False,
        ).returncode
        != 0
    ):
        raise Stop(
            "This copy has commits of its own that the new version does not have.",
            "Keep them on another branch, or install the new version in a new folder "
            "and restore your newest backup there.",
        )
    was_running = bool(running("server"))
    has_data = (DATA / "PG_VERSION").is_file()
    if has_data:
        backup()
    stop(quiet=True)
    if (DATA / "postmaster.pid").exists():
        raise Stop(
            "Another program still uses the database.",
            "Stop other CostraMesh commands, then run ./costra update again.",
        )
    saved = HOME / "before-update"
    if has_data:
        copy_data(DATA, saved)
    try:
        git("merge", "-q", "--ff-only", target)
        install()
        start()
    except BaseException as error:
        print(f"The update failed: {error} Going back.")
        stop(quiet=True)
        git("reset", "-q", "--hard", before)
        install()
        if has_data:
            failed = HOME / "failed-update"
            shutil.rmtree(failed, ignore_errors=True)
            DATA.rename(failed)
            copy_data(saved, DATA)
        if was_running:
            start()
        raise Stop(
            "The update failed. The earlier version and its data are back.",
            f"Read the end of {LOG} and report it. CostraMesh works as before.",
        ) from error
    shutil.rmtree(saved, ignore_errors=True)
    if not was_running:
        stop(quiet=True)
    print(f"Updated to {git('rev-parse', '--short', 'HEAD')}.")


def status():
    up = running("server") and ready()
    print(f"Server: running, http://127.0.0.1:{PORT}/" if up else "Server: stopped")
    age = newest_backup()
    print("Backup: none yet" if age is None else f"Backup: {age:.0f} hours old")


def first_backup(wait=30):
    """Just after the first start that backup is still being made, which is no fault."""
    until = time.monotonic() + wait
    while running("backups") and newest_backup() is None and time.monotonic() < until:
        time.sleep(0.5)


def doctor():
    first_backup()
    status()
    words = [str(PYTHON), "-m", "doctor"]
    if (DATA / "PG_VERSION").is_file():
        words.append(str(DATA))
        if BACKUPS.is_dir():
            words += ["--backups", str(BACKUPS)]
    if running("server"):
        words += ["--url", f"http://127.0.0.1:{PORT}"]
    if len(words) == 3:
        print("Nothing more to check. Next step: ./costra start")
        return 0
    code = subprocess.run(words, cwd=ROOT, env=environment(), check=False).returncode
    if code:
        print(f"Next step: act on the findings above. The log is {LOG}.")
    return code


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="./costra", description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            *("start", "stop", "status", "update", "backup", "restore", "doctor"),
            "keep-backups",
        ],
    )
    parser.add_argument(
        "what", nargs="?", help="restore: a backup folder. update: a version"
    )
    chosen = parser.parse_args(arguments)
    try:
        if os.getenv("DATABASE_URL"):
            raise Stop(
                "./costra is for the local database, and DATABASE_URL is set.",
                "Run: unset DATABASE_URL",
            )
        if chosen.action == "update":
            update(chosen.what)
        elif chosen.action == "restore":
            restore(chosen.what)
        elif chosen.action == "doctor":
            return doctor()
        else:
            {
                "start": start,
                "stop": stop,
                "status": status,
                "backup": backup,
                "keep-backups": keep_backups,
            }[chosen.action]()
    except Stop as error:
        print(f"{error}\nNext step: {error.next_step}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - every error gets a next step.
        print(
            f"Stopped by {type(error).__name__}: {error}\n"
            "Next step: run ./costra doctor.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
