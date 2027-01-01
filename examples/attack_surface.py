"""List every address of the API with what opens it: python -m examples.attack_surface

It writes docs/attack-surface.md. A test compares the file with the server, so a new
address cannot appear without somebody reading this list."""

import inspect
import re
from pathlib import Path
from typing import Any

import server

TARGET = Path(__file__).parents[1] / "docs" / "attack-surface.md"
CREDENTIALS = {
    "/admin": "owner token in the body",
    "/invitations/redeem": "single-use invitation",
    "/connect/redeem": "one-time code",
    "/connect/progress": "one-time code that was used in the last hour",
    "/passkeys/login/options": "sandbox ID and a name that has a passkey",
    "/passkeys/login/verify": "passkey",
    "/passkeys/recover": "single-use recovery code",
    "/mcp": "member key of an agent",
    "/membership/requests": "invitation code",
    "/membership/requests/{request_id}/status": "token of the request",
    "/peer/v1/pull": "signature of a paired peer",
    "/sandboxes": "creation code, if the operator set one",
}
HEAD = """# Attack surface

Made by `python -m examples.attack_surface`. Do not edit it by hand. A test fails when it differs from the server.

"Session" is the token that a connected participant holds while the page is open. "Action" is the permission that it needs, and [access control](protected-rooms.md) says which role has it. "Owner token" means both. A worker key opens only the runs of one agent.

| Method | Address | Opened by | Action |
| --- | --- | --- | --- |
"""


def every(router):
    for route in router.routes:
        if hasattr(route, "path"):
            yield route
        else:
            yield from every(route.original_router)


def table():
    rows = []
    for route in every(server.app):
        methods = getattr(route, "methods", None) or {"WebSocket"}
        path = route.path
        endpoint: Any = getattr(route, "endpoint", None)
        plain = inspect.isfunction(endpoint) or inspect.ismethod(endpoint)
        code = inspect.getsource(endpoint) if plain else ""
        taken = inspect.signature(endpoint).parameters if plain else {}
        action = re.search(r"access\(\s*\w+,\s*\"([\w.]+)\"", code)
        if path in CREDENTIALS and "POST" in methods and not action:
            opened = CREDENTIALS[path]
        elif path.startswith("/gateway/worker"):
            opened = "worker key"
        elif methods == {"WebSocket"}:
            opened = "sandbox ID, name and member key"
        elif "x_owner" in taken:
            opened = "session and owner token"
        elif "authorization" in taken:
            opened = "session"
        else:
            opened = "**nothing**"
        for method in sorted(methods - {"HEAD"}):
            rows.append((path, method, opened, action[1] if action else ""))
    return "".join(
        f"| {method} | `{path}` | {opened} | {f'`{action}`' if action else ''} |\n"
        for path, method, opened, action in sorted(rows)
    )


if __name__ == "__main__":
    TARGET.write_text(HEAD + table())
