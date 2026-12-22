"""Offline drills for the embedded PostgreSQL profile. Restore only trusted archives."""

import argparse
import hashlib
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pgserver
import psycopg

import mission_log
import planning
import schema

BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"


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


def inventory(db):
    """Fingerprint private data without writing any payload into the manifest."""
    digest = hashlib.sha256()

    def add(value):
        digest.update(json.dumps(value, sort_keys=True, default=str).encode() + b"\n")

    files = size = missions = messages = 0
    for row in db.execute(
        "select room,id,version,octet_length(content),encode(sha256(content),'hex') from versions order by room,id,version"
    ):
        add(row)
        files += 1
        size += row[3]
    for room, mid in db.execute("select room,id from missions order by room,id"):
        add([room, mid, mission_log.read(db, room, mid)])
        missions += 1
    with db.cursor(name="replay_check") as rows:
        rows.execute(
            "select room,id,name,body,nonce,sent,signer,signature from messages order by room,id"
        )
        for row in rows:
            add(row)
            messages += 1
    return {
        "versions": files,
        "bytes": size,
        "missions": missions,
        "messages": messages,
        "digest": digest.hexdigest(),
    }


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def backup(url, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    archive = directory / "database.dump"
    with psycopg.connect(url) as db:
        db.execute("set transaction isolation level repeatable read, read only")
        row = db.execute("select pg_export_snapshot()").fetchone()
        assert row is not None
        snapshot = row[0]
        expected = inventory(db)
        subprocess.run(
            [
                BIN / "pg_dump",
                "--format=custom",
                "--no-acl",
                "--snapshot",
                snapshot,
                "--file",
                archive,
                url,
            ],
            check=True,
        )
    manifest = {"format": 1, "sha256": checksum(archive), "inventory": expected}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return expected


def restore(directory, target):
    archive = directory / "database.dump"
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["format"] != 1 or checksum(archive) != manifest["sha256"]:
        raise ValueError("Backup integrity check failed")
    with local(target, fresh=True) as url:
        with psycopg.connect(url) as db:
            db.execute("create table mesh_restore_pending (started timestamptz)")
        subprocess.run(
            [
                BIN / "pg_restore",
                "--single-transaction",
                "--no-owner",
                "--no-acl",
                "--dbname",
                url,
                archive,
            ],
            check=True,
        )
        with psycopg.connect(url) as db:
            db.execute("drop table mesh_restore_pending")
            prior = schema.begin(db)
            schema.migrate(db, prior)
            actual = inventory(db)
            if actual != manifest["inventory"]:
                raise ValueError("Restored data differs from snapshot")
            # A request used after the snapshot must never be executable again.
            circle_table = db.execute("select to_regclass('circles')").fetchone()
            if circle_table and circle_table[0]:
                db.execute("delete from circles")
            code_table = db.execute("select to_regclass('code_leases')").fetchone()
            if code_table and code_table[0]:
                db.execute("delete from code_leases")
            wake_table = db.execute(
                "select to_regclass('wake_subscriptions')"
            ).fetchone()
            if wake_table and wake_table[0]:
                db.execute("delete from wake_subscriptions")
            peer_table = db.execute("select to_regclass('peer_links')").fetchone()
            if peer_table and peer_table[0]:
                db.execute("delete from peer_links")
            db.execute("delete from invitations")
            db.execute("delete from sandbox_invites")
            # An older snapshot cannot establish whether a queued hosted call was sent later.
            db.execute("""
                update generation_runs set state=case when route->>'provider'='deterministic'
                    then 'cancelled' else 'indeterminate' end
                where state in ('queued','running')
            """)
            db.execute("delete from generation_jobs")
            db.execute("delete from wasm_jobs")
            db.execute("update work_leases set expires=now()")
            for (room,) in db.execute("select distinct room from work_leases").fetchall():
                planning.expire_leases(db, room)
            db.execute("update membership_requests set state='rejected' where state='requested'")
            db.execute(
                "update outbound_requests set state='cancelled' where state in ('pending','approved')"
            )
            db.execute(
                "update file_requests set state='revoked' where state in ('pending','approved')"
            )
            jobs = db.execute(
                "delete from reader_jobs returning room,mission"
            ).fetchall()
            for room, mid in jobs:
                state = mission_log.read(db, room, mid)
                mission_log.append(
                    db,
                    room,
                    mid,
                    "system:restore",
                    state,
                    "mission.cancelled",
                    status="cancelled",
                )
            db.execute("delete from rooms where expires<=now()")
            return {"verified": actual, "cancelled_jobs": len(jobs)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore", "rollback-indexes"])
    parser.add_argument("data", type=Path, help="Existing source or NEW restore target")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if os.getenv("DATABASE_URL"):
        parser.error("Embedded profile only. Do not set DATABASE_URL.")
    if args.action != "rollback-indexes" and not args.archive:
        parser.error("--archive required")
    if args.action == "restore":
        print(restore(args.archive, args.data))
    else:
        with local(args.data) as url:
            if args.action == "backup":
                print(backup(url, args.archive))
            else:
                with psycopg.connect(url) as db:
                    schema.rollback_indexes(db)


if __name__ == "__main__":
    main()
