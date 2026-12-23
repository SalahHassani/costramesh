"""Small local envelope store for protected rooms, with a deployment-supplied root."""

import os
import secrets
from base64 import b64decode
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

SCHEMA = """
create table if not exists credentials(
 room bigint, plugin text, wrapped bytea not null, ciphertext bytea not null,
 primary key(room,plugin),foreign key(room,plugin) references installations on delete cascade);
"""


def root_key(create: bool) -> bytes:
    configured = os.getenv("MESH_VAULT_KEY")
    try:
        if configured:
            key = b64decode(configured, validate=True)
        else:
            if os.getenv("DATABASE_URL"):
                raise HTTPException(
                    503, "Configure MESH_VAULT_KEY before saving credentials."
                )
            path = (
                Path(os.getenv("PG_LOCAL_DIR", ".data/postgres")).resolve().parent
                / "vault.key"
            )
            if create and not path.exists():
                with open(
                    path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
                ) as f:
                    f.write(AESGCM.generate_key(bit_length=256))
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError
            key = path.read_bytes()
        if len(key) != 32:
            raise ValueError
        return key
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "Vault key unavailable or invalid.") from exc


def hosted_context(room) -> bytes:
    return f"CostraMesh/hosted/{room}".encode()


def agent_context(room, agent, provider) -> bytes:
    return f"CostraMesh/agent-provider/1/{room}/{agent}/{provider}".encode()


def seal(key: bytes, data: bytes, context: bytes) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, data, context)


def unseal(key: bytes, data: bytes, context: bytes) -> bytes:
    return AESGCM(key).decrypt(data[:12], data[12:], context)


class SecretStore:
    def save(self, db, room: int, value: str):
        if (
            not value.isascii()
            or not value.isprintable()
            or not value.strip()
            or len(value) > 4096
        ):
            raise HTTPException(400, "Invalid provider key.")
        context = hosted_context(room)
        data_key = AESGCM.generate_key(bit_length=256)
        wrapped = seal(root_key(True), data_key, context)
        ciphertext = seal(data_key, value.encode(), context)
        db.execute(
            """insert into credentials values(%s,'hosted',%s,%s) on conflict(room,plugin)
   do update set wrapped=excluded.wrapped,ciphertext=excluded.ciphertext""",
            (room, wrapped, ciphertext),
        )

    def get(self, db, room: int) -> str:
        row = db.execute(
            "select wrapped,ciphertext from credentials where room=%s and plugin='hosted'",
            (room,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "The owner must first save a provider key.")
        context = hosted_context(room)
        try:
            key = unseal(root_key(False), row[0], context)
            return unseal(key, row[1], context).decode()
        except (InvalidTag, ValueError) as exc:
            raise HTTPException(503, "Unable to open the saved credential.") from exc
