"""Replace the vault key without typing any provider key again.

A protected sandbox's hosted key is sealed with a key of its own, and only that one is
sealed anew. Agent provider keys are opened and sealed with the new key. Everything
happens in one transaction. With the key file, run it again after an interruption: it
finishes what it began. With MESH_VAULT_KEY, set MESH_VAULT_KEY_NEW for the run and use
that value as MESH_VAULT_KEY afterwards.
"""

import argparse
import os
from base64 import b64decode
from pathlib import Path

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core import secret_files
from security import vault


def reseal(db, old: bytes, new: bytes) -> int:
    """Seal everything with the new key. What it already opens is left alone."""

    def fresh(data, context):
        try:
            vault.unseal(new, data, context)
            return None
        except InvalidTag:
            return vault.seal(new, vault.unseal(old, data, context), context)

    changed = 0
    for room, plugin, wrapped in db.execute(
        "select room,plugin,wrapped from credentials for update"
    ).fetchall():
        sealed = fresh(wrapped, vault.hosted_context(room))
        if sealed:
            db.execute(
                "update credentials set wrapped=%s where room=%s and plugin=%s",
                (sealed, room, plugin),
            )
            changed += 1
    for room, agent, provider, ciphertext in db.execute(
        "select room,agent,provider,ciphertext from agent_credentials for update"
    ).fetchall():
        sealed = fresh(ciphertext, vault.agent_context(room, agent, provider))
        if sealed:
            db.execute(
                "update agent_credentials set ciphertext=%s where room=%s and agent=%s",
                (sealed, room, agent),
            )
            changed += 1
    return changed


def rotate_file(url: str, place: Path) -> int:
    path, waiting = place / "vault.key", place / "vault.key.new"
    old = vault.root_key(False)
    if not waiting.exists():
        with open(
            waiting, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as file:
            file.write(AESGCM.generate_key(bit_length=256))
            file.flush()
            os.fsync(file.fileno())
    new = waiting.read_bytes()
    with psycopg.connect(url) as db:
        changed = reseal(db, old, new)
    os.replace(waiting, path)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "data", nargs="?", default=os.getenv("PG_LOCAL_DIR", ".data/postgres")
    )
    chosen = parser.parse_args()
    secret_files.load()
    url = os.getenv("DATABASE_URL")
    if url:
        value = os.getenv("MESH_VAULT_KEY_NEW", "")
        new = b64decode(value or "=", validate=False)
        if len(new) != 32:
            parser.error("Set MESH_VAULT_KEY_NEW to 32 new bytes in base64.")
        with psycopg.connect(url) as db:
            changed = reseal(db, vault.root_key(False), new)
        print(
            f"{changed} saved keys sealed anew. Now make the new value MESH_VAULT_KEY."
        )
        return
    import pgserver

    data = Path(chosen.data).resolve()
    if not (data / "PG_VERSION").is_file():
        parser.error(f"No CostraMesh data in {data}.")
    os.environ["PG_LOCAL_DIR"] = str(data)
    if not (data.parent / "vault.key").exists():
        print("No provider key was ever saved. There is nothing to replace.")
        return
    server = pgserver.get_server(data, cleanup_mode="stop")
    try:
        changed = rotate_file(server.get_uri(), data.parent)
    finally:
        server.cleanup()
    print(f"{changed} saved keys sealed with a new vault key.")


if __name__ == "__main__":
    main()
