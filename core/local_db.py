"""A PostgreSQL of this computer, in a folder, for the command line tools."""

from contextlib import contextmanager

import pgserver


@contextmanager
def local(path, *, fresh=False):
    if fresh:
        path.mkdir(mode=0o700, parents=True, exist_ok=False)
    elif not (path / "PG_VERSION").is_file():
        raise ValueError("Expected an existing PostgreSQL data directory")
    instance = pgserver.get_server(path.resolve())
    try:
        yield instance.get_uri()
    finally:
        instance.cleanup()
