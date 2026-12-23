"""Seal a backup so that the computer that makes it cannot open it again.

The server has only a public key. The private key stays with the operator, somewhere
else. Each part of the file is checked, in its place and up to the last one.
"""

import base64
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"CostraMesh backup 1\n"
PART = 1024 * 1024
RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def derive(shared, ours, theirs):
    """X25519 alone gives a point. The keys of both sides are part of what is derived."""
    return HKDF(hashes.SHA256(), 32, None, MAGIC + ours + theirs).derive(shared)


def make_key(path):
    """Write a new private key that only its owner can read, and return the public one."""
    key = X25519PrivateKey.generate()
    text = base64.b64encode(key.private_bytes_raw())
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as target:
        target.write(text + b"\n")
    return base64.b64encode(key.public_key().public_bytes(*RAW)).decode()


def recipient(text):
    try:
        return X25519PublicKey.from_public_bytes(base64.b64decode(text, validate=True))
    except ValueError as error:
        raise ValueError(
            "MESH_BACKUP_RECIPIENT is not a public key of recovery."
        ) from error


def private(path):
    try:
        text = Path(path).read_text().strip()
        return X25519PrivateKey.from_private_bytes(
            base64.b64decode(text, validate=True)
        )
    except ValueError as error:
        raise ValueError("This file is not a private key of recovery.") from error


def nonce(number, last):
    """The place of a part, and whether it is the last. Each file has its own key."""
    return number.to_bytes(11) + (b"\1" if last else b"\0")


def seal(source, target, public):
    own = X25519PrivateKey.generate()
    ours, theirs = (key.public_bytes(*RAW) for key in (own.public_key(), public))
    cipher = AESGCM(derive(own.exchange(public), ours, theirs))
    with open(source, "rb") as given, open(target, "xb") as sealed:
        sealed.write(MAGIC + ours)
        part, number = given.read(PART), 0
        while True:
            following = given.read(PART)
            sealed.write(cipher.encrypt(nonce(number, not following), part, None))
            if not following:
                break
            part, number = following, number + 1
        sealed.flush()
        os.fsync(sealed.fileno())


def unseal(source, target, key):
    with open(source, "rb") as sealed, open(target, "xb") as opened:
        head = sealed.read(len(MAGIC) + 32)
        if head[: len(MAGIC)] != MAGIC or len(head) != len(MAGIC) + 32:
            raise ValueError("This is not a sealed backup.")
        theirs = head[len(MAGIC) :]
        shared = key.exchange(X25519PublicKey.from_public_bytes(theirs))
        ours = key.public_key().public_bytes(*RAW)
        cipher = AESGCM(derive(shared, theirs, ours))
        part, number = sealed.read(PART + 16), 0
        while True:
            following = sealed.read(PART + 16)
            try:
                opened.write(cipher.decrypt(nonce(number, not following), part, None))
            except InvalidTag as error:
                raise ValueError(
                    "The key does not open this backup, or the backup was changed."
                ) from error
            if not following:
                return
            part, number = following, number + 1
