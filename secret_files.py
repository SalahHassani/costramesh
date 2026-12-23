"""Secrets that the operator keeps in files, such as the mounted secrets of a container."""

import json
import os
from pathlib import Path

NAMES = (
    "DATABASE_URL",
    "MESH_VAULT_KEY",
    "MESH_AUDIT_KEY",
    "MESH_PEER_SECRET",
    "MESH_WAKE_SECRET",
    "MESH_CREATION_CODE",
    "MESH_METRICS_TOKEN",
)
LIMIT = 64 * 1024


def tool_tokens(environ):
    try:
        servers = json.loads(environ.get("MESH_MCP_SERVERS") or "{}")
        return [str(entry["token_env"]) for entry in servers.values()]
    except (ValueError, AttributeError, TypeError, KeyError):
        return []  # The tool runtime reports a wrong list.


def load(environ=os.environ):
    """Read NAME from the file in NAME_FILE. Errors name the variable, never its content."""
    for name in (*NAMES, *tool_tokens(environ)):
        place = environ.get(name + "_FILE")
        if not place:
            continue
        if environ.get(name):
            raise RuntimeError(f"Set {name} or {name}_FILE, not both.")
        try:
            with Path(place).open("rb") as f:
                value = f.read(LIMIT + 1).decode().strip()
        except (OSError, UnicodeDecodeError) as error:
            raise RuntimeError(f"Cannot read the file in {name}_FILE.") from error
        if not value or len(value) > LIMIT or "\0" in value:
            raise RuntimeError(f"The file in {name}_FILE has no usable value.")
        environ[name] = value
        # Loading again, or in a child process, must not find both.
        del environ[name + "_FILE"]
