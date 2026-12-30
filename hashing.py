"""The one way a secret is turned into what the database keeps."""

import hashlib


def digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()
