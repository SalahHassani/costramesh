"""Back up, check and restore a CostraMesh database. Restore only trusted archives.

With DATABASE_URL (or DATABASE_URL_FILE) the commands use that PostgreSQL server.
Without it they use an embedded data directory."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pgserver
import psycopg
from psycopg import conninfo, sql

import schema
from agents import agent_runs
from core import sealing, secret_files
from core.local_db import local
from core.work_records import ACTIVE
from missions import mission_log, planning
from security import access_control as acl

BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"
DATED = "%Y%m%dT%H%M%SZ"
# PostgreSQL 16.16 marks columns for itself. An older pg_dump, such as the bundled one,
# writes the mark into the archive, and no older server accepts it.
INTERNAL = re.compile(
    rb"^ALTER TABLE ONLY \S+ ALTER COLUMN \S+ SET \(pg_attver=\d+\);\n", re.MULTILINE
)


def client(program, url, *options, input=None):
    """Run a PostgreSQL program. Its password must not be in the list of processes."""
    known = conninfo.conninfo_to_dict(url)
    password = known.pop("password", None)
    subprocess.run(
        [BIN / program, "--dbname", conninfo.make_conninfo("", **known), *options],
        env={**os.environ, **({"PGPASSWORD": str(password)} if password else {})},
        input=input,
        check=True,
    )


def one_clock(db):
    """Times are part of the fingerprints, and each database shows its own time zone."""
    db.execute("set local time zone 'UTC'")


def inventory(db):
    """Fingerprint private data without writing any payload into the manifest."""
    one_clock(db)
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


def workspace_inventory(db, tables):
    """The inventory of archives in format 2, which names the tables it compared."""
    digest = hashlib.sha256()
    counts = {}
    for table in tables:
        digest.update(table.encode() + b"\n")
        count = 0
        with db.cursor(name="workspace_inventory") as rows:
            rows.execute(
                sql.SQL("""
                select to_jsonb(t) - array['created','expires','heartbeat','sent']::text[] as payload
                from {} as t order by payload
            """).format(sql.Identifier(table))
            )
            for (row,) in rows:
                digest.update(
                    json.dumps(row, sort_keys=True, default=str).encode() + b"\n"
                )
                count += 1
        counts[table] = count
    return {"tables": counts, "digest": digest.hexdigest()}


def full_inventory(db):
    """Rows and a digest for every table there is, so a new table cannot be forgotten."""
    one_clock(db)
    found: dict[str, list[tuple[str, str]]] = {}
    for table, column, kind in db.execute(
        """select t.table_name,c.column_name,c.data_type from information_schema.tables t
        join information_schema.columns c using(table_schema,table_name)
        where t.table_schema='public' and t.table_type='BASE TABLE'
        order by t.table_name,c.ordinal_position"""
    ):
        found.setdefault(table, []).append((column, kind))
    result = {}
    for table, columns in found.items():
        # Files are compared by their hash, so a large one is not held in memory.
        parts = [
            sql.SQL(
                "encode(sha256({}),'hex')" if kind == "bytea" else "{}::text"
            ).format(sql.Identifier(column))
            for column, kind in columns
        ]
        digest, count = hashlib.sha256(), 0
        with db.cursor(name="full_inventory") as rows:
            rows.execute(
                sql.SQL(
                    "select line from (select jsonb_build_array({})::text as line from {}) t "
                    'order by line collate "C"'
                ).format(sql.SQL(",").join(parts), sql.Identifier(table))
            )
            for (line,) in rows:
                digest.update(line.encode() + b"\n")
                count += 1
        result[table] = {"rows": count, "digest": digest.hexdigest()}
    # A cursor that restarted would hide new events from clients.
    counters = db.execute(
        "select sequencename,last_value from pg_sequences where schemaname='public' order by 1"
    ).fetchall()
    return {"tables": result, "counters": dict(counters)}


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def backup(url, directory):
    """Copy the database as it is. Use close() before the copy goes anywhere else."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    archive = directory / "database.dump"
    with psycopg.connect(url) as db:
        db.execute("set transaction isolation level repeatable read, read only")
        row = db.execute("select pg_export_snapshot()").fetchone()
        assert row is not None
        snapshot = row[0]
        expected = inventory(db)
        expected["all"] = full_inventory(db)
        client(
            "pg_dump",
            url,
            "--format=custom",
            "--no-acl",
            "--snapshot",
            snapshot,
            "--file",
            archive,
        )
    manifest = {
        "format": 3,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": checksum(archive),
        "inventory": expected,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return expected


def close(directory, target, recipient):
    """A copy of this backup that only the holder of the private key can open."""
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    sealed = target / "database.sealed"
    sealing.seal(directory / "database.dump", sealed, recipient)
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest |= {"format": 4, "sealed_sha256": checksum(sealed)}
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2))


@contextmanager
def opened(directory, key=None):
    """A checked backup that can be read, whether it was sealed or not."""
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["format"] != 4:
        yield directory, intact(directory)
        return
    sealed = directory / "database.sealed"
    if checksum(sealed) != manifest["sealed_sha256"]:
        raise ValueError("Backup integrity check failed")
    if key is None:
        raise ValueError("This backup is sealed. Name its private key with --key.")
    with tempfile.TemporaryDirectory(prefix="mesh-open-") as place:
        sealing.unseal(sealed, Path(place) / "database.dump", key)
        text = json.dumps({**manifest, "format": 3})
        (Path(place) / "manifest.json").write_text(text)
        yield Path(place), intact(Path(place))


def restore(directory, target, key=None, *, keep_members=False):
    """Restore into a new embedded data directory."""
    with opened(directory, key) as (place, manifest), local(target, fresh=True) as url:
        return load(place, manifest, url, keep_members)


def restore_server(directory, url, key=None, *, keep_members=False):
    """Restore into the empty database of a PostgreSQL server."""
    with psycopg.connect(url) as db:
        row = db.execute(
            "select count(*) from pg_class where relnamespace='public'::regnamespace"
        ).fetchone()
        if row is None or row[0]:
            raise ValueError("The database is not empty. Restore into a new one.")
    with opened(directory, key) as (place, manifest):
        return load(place, manifest, url, keep_members)


def intact(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    archive = directory / "database.dump"
    if manifest["format"] not in (1, 2, 3) or checksum(archive) != manifest["sha256"]:
        raise ValueError("Backup integrity check failed")
    return manifest


def load(directory, manifest, url, keep_members=False):
    with psycopg.connect(url) as db:
        db.execute("create table mesh_restore_pending (started timestamptz)")
    archive = directory / "database.dump"
    options = ("--no-owner", "--no-acl")
    script = subprocess.run(
        [BIN / "pg_restore", *options, "--section=pre-data", "--file=-", archive],
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    # This section has only definitions, so no stored text can look like these lines.
    client(
        "psql",
        url,
        *("--no-psqlrc", "--quiet", "--single-transaction"),
        *("--set=ON_ERROR_STOP=1", "--file=-", "--output", os.devnull),
        input=INTERNAL.sub(b"", script),
    )
    for section in ("data", "post-data"):
        client(
            "pg_restore",
            url,
            *("--single-transaction", f"--section={section}", *options, archive),
        )
    with psycopg.connect(url) as db:
        db.execute("drop table mesh_restore_pending")
        prior = schema.begin(db)
        extra = {}
        if manifest["format"] == 2:
            tables = manifest["inventory"]["workspace"]["tables"]
            extra["workspace"] = workspace_inventory(db, tables)
        elif manifest["format"] == 3:
            extra["all"] = full_inventory(db)
        schema.migrate(db, prior)
        actual = {**inventory(db), **extra}
        if actual != manifest["inventory"]:
            raise ValueError("Restored data differs from snapshot")
        acl.act(db, "system:restore")
        # Cursors that clients hold belong to the history that was backed up.
        db.execute("update mesh_history set epoch=gen_random_uuid()")
        # A request used after the snapshot must never be executable again.
        circle_table = db.execute("select to_regclass('circles')").fetchone()
        if circle_table and circle_table[0]:
            db.execute("delete from circles")
        code_table = db.execute("select to_regclass('code_leases')").fetchone()
        if code_table and code_table[0]:
            db.execute("delete from code_leases")
        wake_table = db.execute("select to_regclass('wake_subscriptions')").fetchone()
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
        db.execute("delete from worker_heartbeats")
        db.execute("delete from api_processes")
        db.execute("delete from request_limits")
        # Nobody can tell from here which members lost their access after the snapshot.
        # The owner token still works, and gives its holder a new key.
        suspended = 0
        if not keep_members:
            suspended = db.execute(
                "update member_keys set expires=now() where expires>now()"
            ).rowcount
            # A public receipt may have been withdrawn since. It can be published again.
            db.execute(
                "update mission_receipts set revoked=now() where revoked is null"
            )
        db.execute("delete from wasm_jobs")
        # The archive may predate a revocation, so every worker must connect again.
        db.execute("update gateway_credentials set revoked=now() where revoked is null")
        db.execute("update gateway_workers set heartbeat=null")
        db.execute("delete from gateway_requests")
        db.execute("""
            update artifact_checks set state='cancelled',fence=null,deadline=null
            where state in ('queued','running')
        """)
        db.execute("""
            update workspace_checks set state='cancelled',fence=null,deadline=null
            where state in ('queued','running')
        """)
        active = db.execute(
            "select room,id from agent_runs where state=any(%s)",
            (list(ACTIVE),),
        ).fetchall()
        for room, rid in active:
            run = agent_runs.load(db, room, rid)
            agent_runs.cancel_for_revision(
                db, room, run["task"], "Agent run stopped during backup restore."
            )
            agent_runs.set_task_state(db, room, run, "waiting")
        db.execute("update work_leases set expires=now()")
        for (room,) in db.execute("select distinct room from work_leases").fetchall():
            planning.expire_leases(db, room)
        db.execute(
            "update membership_requests set state='rejected' where state='requested'"
        )
        db.execute(
            "update outbound_requests set state='cancelled' where state in ('pending','approved')"
        )
        db.execute(
            "update file_requests set state='revoked' where state in ('pending','approved')"
        )
        # It may have been used or taken back after the snapshot, so a person decides again.
        db.execute(
            "update task_changes set publish_state=null where publish_state='approved' and pull_url is null"
        )
        jobs = db.execute("delete from reader_jobs returning room,mission").fetchall()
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
        schema.remove_rooms(db, "expires<=now()")
        db.execute(
            """insert into security_events(room,kind,actor)
            select id,'sandbox.restored','system:restore' from rooms"""
        )
        db.execute(
            """insert into work_events(room,actor,kind,payload)
            select id,'system:restore','sandbox.restored','{}' from rooms"""
        )
        return {
            "verified": actual,
            "cancelled_jobs": len(jobs),
            "suspended_members": suspended,
        }


def verify(directory, key=None):
    """Restore into a temporary database, compare everything and throw it away."""
    with tempfile.TemporaryDirectory(prefix="mesh-verify-") as place:
        return restore(directory, Path(place) / "database", key)


def rotate(url, folder, keep, recipient=None):
    """Make a dated backup, prove that it restores, and only then drop the oldest.

    With a recipient, the readable copy exists only in the temporary folder."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder / ".lock", "a") as lock:
        # The daily backup and one by hand can start together. The second one waits.
        fcntl.flock(lock, fcntl.LOCK_EX)
        for left in folder.glob("*Z.unfinished"):
            shutil.rmtree(left)  # An earlier process was killed.
        name = datetime.now(UTC).strftime(DATED)
        unfinished = folder / f"{name}.unfinished"
        try:
            if recipient:
                with tempfile.TemporaryDirectory(prefix="mesh-backup-") as place:
                    plain = Path(place) / "backup"
                    backup(url, plain)
                    verify(plain)
                    close(plain, unfinished, recipient)
            else:
                backup(url, unfinished)
                verify(unfinished)
        except BaseException:
            shutil.rmtree(unfinished, ignore_errors=True)
            raise
        unfinished.rename(folder / name)
        for old in dated(folder)[:-keep]:
            shutil.rmtree(old)
        return folder / name


def dated(folder):
    """The backups that rotate made, oldest first. Other entries are left alone."""
    found = []
    for place in folder.iterdir():
        try:
            datetime.strptime(place.name, DATED)
        except ValueError:
            continue
        if place.is_dir() and not place.is_symlink():
            found.append(place)
    return sorted(found)


def repeat(url, folder, keep, hours, recipient=None):
    while True:
        wait = hours
        try:
            made = rotate(url, folder, keep, recipient)
            print(f"Backup {made.name} made and verified.")
        except (psycopg.Error, subprocess.CalledProcessError, OSError, ValueError) as e:
            if not hours:
                raise
            # The next one may work. python -m doctor reports a backup that is too old.
            print(f"Backup failed: {type(e).__name__}")
            wait = min(hours, 1)
        sys.stdout.flush()
        if not hours:
            return
        time.sleep(wait * 3600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            *("backup", "restore", "verify", "rotate"),
            *("make-key", "rollback-indexes"),
        ],
        help="rotate makes a dated, verified backup and removes the oldest. "
        "make-key makes the key that opens sealed backups",
    )
    parser.add_argument(
        "data",
        type=Path,
        nargs="?",
        help="Embedded directory: existing source or NEW restore target",
    )
    parser.add_argument("--archive", type=Path, help="Backup, or folder for rotate")
    parser.add_argument(
        "--keep", type=int, default=14, help="Backups that rotate keeps"
    )
    parser.add_argument(
        "--key", type=Path, help="Private key of sealed backups. Never on the server"
    )
    parser.add_argument(
        "--keep-members",
        action="store_true",
        help="Leave member keys valid. Only if nobody lost access since the backup",
    )
    parser.add_argument("--every", type=float, default=0, help="Hours between backups")
    args = parser.parse_args()
    secret_files.load()
    server = os.getenv("DATABASE_URL")
    if args.action == "make-key":
        if not args.key:
            parser.error("--key required: the new file for the private key")
        print("MESH_BACKUP_RECIPIENT=" + sealing.make_key(args.key))
        return
    key = sealing.private(args.key) if args.key else None
    text = os.getenv("MESH_BACKUP_RECIPIENT")
    recipient = sealing.recipient(text) if text else None
    if args.action != "rollback-indexes" and not args.archive:
        parser.error("--archive required")
    if args.keep < 1 or args.every < 0:
        parser.error("--keep must be at least 1 and --every not negative")
    if args.action == "verify":
        if args.data:
            parser.error("verify uses its own temporary database.")
        checked = verify(args.archive, key)["verified"]
        print(f"Verified {len(checked.get('all', {}).get('tables', ()))} tables.")
        return
    if bool(server) == bool(args.data):
        parser.error("Set DATABASE_URL, or name the embedded data directory.")
    if args.action == "rollback-indexes" and server:
        parser.error("rollback-indexes is for the embedded profile only.")
    if args.action == "restore":
        report = (
            restore_server(args.archive, server, key, keep_members=args.keep_members)
            if server
            else restore(args.archive, args.data, key, keep_members=args.keep_members)
        )
        tables = report["verified"].get("all", {}).get("tables", {})
        print(f"Restored and compared {len(tables)} tables.")
        if report["suspended_members"]:
            print(
                f"{report['suspended_members']} member keys no longer work. Each owner "
                "gets a new one with the owner token, and gives new ones to the others."
            )
        return
    with nullcontext(server) if server else local(args.data) as url:
        if args.action == "backup":
            if recipient:
                with tempfile.TemporaryDirectory(prefix="mesh-backup-") as place:
                    print(backup(url, Path(place) / "backup"))
                    close(Path(place) / "backup", args.archive, recipient)
            else:
                print(backup(url, args.archive))
        elif args.action == "rotate":
            repeat(url, args.archive, args.keep, args.every, recipient)
        else:
            with psycopg.connect(url) as db:
                schema.rollback_indexes(db)


if __name__ == "__main__":
    main()
