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

import agent_runs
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


WORKSPACE_TABLES = (
    "rooms",
    "assignments",
    "member_keys",
    "sandbox_invites",
    "membership_requests",
    "agents",
    "agent_credentials",
    "conversations",
    "conversation_agents",
    "conversation_messages",
    "knowledge_entries",
    "knowledge_versions",
    "knowledge_evidence",
    "primary_missions",
    "primary_mission_versions",
    "work_tasks",
    "work_dependencies",
    "work_events",
    "work_leases",
    "mission_roles",
    "plan_proposals",
    "work_questions",
    "generation_runs",
    "generation_jobs",
    "room_usage_budgets",
    "wasm_jobs",
)
RUNTIME_TABLES = (
    "agent_runs",
    "agent_run_steps",
    "mission_planning_requests",
    "knowledge_assessments",
    "knowledge_vectors",
    "knowledge_consolidation",
    "artifact_checks",
    "message_envelopes",
    "message_recipients",
    "agent_delegations",
    "delegated_tasks",
    "agent_reviews",
    "registered_tools",
    "tool_grants",
    "tool_executions",
    "code_blobs",
    "projects",
    "project_versions",
    "workspaces",
    "workspace_revisions",
    "workspace_checks",
    "gateway_credentials",
    "gateway_workers",
    "gateway_requests",
    "run_artifacts",
    "agent_questions",
)


def workspace_inventory(db, tables=WORKSPACE_TABLES):
    """Fingerprint durable workspace rows without exposing their contents."""
    from psycopg import sql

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
        workspace_schema = db.execute(
            "select to_regclass('generation_jobs')"
        ).fetchone()
        if workspace_schema and workspace_schema[0]:
            tables = WORKSPACE_TABLES + tuple(
                table
                for table in RUNTIME_TABLES
                if (
                    relation := db.execute(
                        "select to_regclass(%s)", (table,)
                    ).fetchone()
                )
                and relation[0]
            )
            expected["workspace"] = workspace_inventory(db, tables)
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
    manifest = {
        "format": 2 if "workspace" in expected else 1,
        "sha256": checksum(archive),
        "inventory": expected,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return expected


def restore(directory, target):
    archive = directory / "database.dump"
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["format"] not in (1, 2) or checksum(archive) != manifest["sha256"]:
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
            workspace = None
            if manifest["format"] == 2:
                counts = manifest["inventory"]["workspace"]["tables"]
                tables = WORKSPACE_TABLES + tuple(
                    table for table in RUNTIME_TABLES if table in counts
                )
                workspace = workspace_inventory(db, tables)
            schema.migrate(db, prior)
            actual = inventory(db)
            if workspace is not None:
                actual["workspace"] = workspace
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
            db.execute("delete from worker_heartbeats")
            db.execute("delete from wasm_jobs")
            # The archive may predate a revocation, so every worker must connect again.
            db.execute("update gateway_credentials set revoked=now() where revoked is null")
            db.execute("update gateway_workers set heartbeat=null")
            db.execute("delete from gateway_requests")
            db.execute("""
                update artifact_checks set state='cancelled',fence=null,deadline=null
                where state in ('queued','running')
            """)
            active = db.execute(
                "select room,id from agent_runs where state=any(%s)",
                (list(agent_runs.ACTIVE),),
            ).fetchall()
            for room, rid in active:
                run = agent_runs.load(db, room, rid)
                agent_runs.cancel_for_revision(
                    db, room, run["task"], "Agent run stopped during backup restore."
                )
                agent_runs.set_task_state(db, room, run, "waiting")
            db.execute("update work_leases set expires=now()")
            for (room,) in db.execute(
                "select distinct room from work_leases"
            ).fetchall():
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
