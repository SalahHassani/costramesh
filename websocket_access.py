"""Browser origin and concurrent socket limits for the room gateway."""

from collections import Counter
from functools import lru_cache
from urllib.parse import urlsplit

from starlette.websockets import WebSocket

Origin = tuple[str, str, int]


def normalize_origin(value: str) -> Origin | None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or any(character.isspace() for character in value)
        ):
            return None
        port = parsed.port
    except ValueError:
        return None
    if port == 0:
        return None
    return (
        parsed.scheme,
        parsed.hostname,
        port or (443 if parsed.scheme == "https" else 80),
    )


@lru_cache(maxsize=8)
def configured_origins(raw: str) -> frozenset[Origin]:
    origins = set()
    for value in raw.split(","):
        if value.strip():
            value = value.strip()
            canonical = normalize_origin(value)
            if canonical is None:
                raise ValueError(
                    "MESH_BROWSER_ORIGINS requires comma-separated http or https origins."
                )
            origins.add(canonical)
    return frozenset(origins)


def allowed(socket: WebSocket, allowlist: frozenset[Origin]) -> bool:
    received = socket.headers.getlist("origin")
    if len(received) > 1:
        return False
    if not received:
        # Native clients still authenticate via the room handshake.
        return True
    origin = normalize_origin(received[0])
    if origin is None:
        return False
    if allowlist:
        return origin in allowlist
    host = socket.headers.get("host", "")
    scheme = "https" if socket.scope["scheme"] == "wss" else "http"
    return origin == normalize_origin(f"{scheme}://{host}")


class Admission:
    def __init__(self, total=256, per_peer=48):
        self.total = total
        self.per_peer = per_peer
        self.active = 0
        self.peers: Counter[str] = Counter()

    def acquire(self, peer):
        if self.active >= self.total or self.peers[peer] >= self.per_peer:
            return False
        self.active += 1
        self.peers[peer] += 1
        return True

    def release(self, peer):
        self.active -= 1
        self.peers[peer] -= 1
        if not self.peers[peer]:
            del self.peers[peer]
