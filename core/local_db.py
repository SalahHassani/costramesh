"""A PostgreSQL of this computer, in a folder, for the server and the command line tools."""

import json
from contextlib import contextmanager

import pgserver
import psutil  # type: ignore[import-untyped]
from pgserver.postgres_server import PostgresServer


def uses_it(pid):
    """If that program can still be one of ours: they are all run by Python."""
    try:
        return "python" in "".join(psutil.Process(pid).cmdline()[:1]).lower()
    except psutil.AccessDenied:
        return True
    except psutil.Error:
        return False


def open_server(path):
    """Start or join the database in a folder.

    The library stops the database when the last program on its list leaves. A program
    that was killed never leaves the list, so the database would run on for ever.
    """
    names = path / ".handle_pids.json"
    with PostgresServer._lock:
        if names.is_file():
            listed = json.loads(names.read_text())
            names.write_text(json.dumps([pid for pid in listed if uses_it(pid)]))
    return pgserver.get_server(path)


@contextmanager
def local(path, *, fresh=False):
    if fresh:
        path.mkdir(mode=0o700, parents=True, exist_ok=False)
    elif not (path / "PG_VERSION").is_file():
        raise ValueError("Expected an existing PostgreSQL data directory")
    instance = open_server(path.resolve())
    try:
        yield instance.get_uri()
    finally:
        instance.cleanup()
