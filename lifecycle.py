"""How long each kind of data is kept, and what removes it.

Every table has a class. Temporary rows are always removed. History is removed only when
the operator asks for it, only from accepted missions, and only after it was archived.
Audit records and deliverables stay as long as their sandbox.
"""

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import time
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from core import secret_files
from core.local_db import local
from core.work_records import ACTIVE as UNFINISHED

SCHEMA = """
create table storage_samples(
 day date not null default current_date, name text not null, rows bigint not null,
 bytes bigint not null, primary key(day,name));
create index gateway_request_age on gateway_requests(created);
"""
LOG = logging.getLogger(__name__)
ACTIVE, TEMPORARY, HISTORY = "active state", "temporary", "mission history"
AUDIT, DELIVERABLE, ANALYTICS = "audit and security", "deliverable", "analytics"
CLASSES = {
    ACTIVE: """briefs agent_notes agents agreements extensions suggestions assignments temp_rights passkeys recovery_codes chat_agents chat_tasks chat_turns circles code_leases code_projects conversation_agents
        credentials generation_jobs goal_checks installations member_keys memory mission_roles mission_templates
        mesh_schema mesh_history peer_links primary_missions profiles registered_tools
        room_usage_budgets shared_memory_policies usage_limits usage_policies rooms shared_tools tasks tool_grants wake_subscriptions
        wasm_jobs work_dependencies work_leases work_tasks reader_jobs""",
    TEMPORARY: """api_processes api_sessions connect_codes mcp_read passkey_challenges passkey_confirmed web_sessions request_limits gateway_requests peer_nonces wake_queue worker_heartbeats mcp_seen""",
    HISTORY: """hand_ins agent_delegations agent_memories agent_memory_versions agent_questions agent_runs artifact_checks
        conversation_messages conversations delegated_tasks envelopes generation_runs
        message_envelopes message_recipients messages mission_events missions
        mission_planning_requests peer_items plan_proposals task_events tool_executions
        task_requests work_questions workspace_checks workspace_revisions workspaces""",
    AUDIT: """agent_credentials agent_reviews mission_acceptances mission_receipts audit audit_checkpoints capability_proofs file_requests gateway_credentials
        gateway_workers invitations membership_requests outbound_requests
        primary_mission_versions worker_trust provider_statements sandbox_invites security_events work_events""",
    DELIVERABLE: """code_blobs code_changes files knowledge_assessments
        knowledge_consolidation knowledge_entries knowledge_evidence knowledge_vectors
        knowledge_versions project_versions projects run_artifacts shared_memories file_text
        shared_memory_decisions task_changes versions""",
    ANALYTICS: "agent_run_steps model_calls storage_samples usage_records",
}
KIND = {table: kind for kind, names in CLASSES.items() for table in names.split()}
# A repeated request is recognised for a day. A worker retries for minutes.
REMOVED = {
    "request_limits": "starts<clock_timestamp()-interval '1 hour'",
    "gateway_requests": "created<clock_timestamp()-interval '1 day'",
    "peer_nonces": "expires<=clock_timestamp()",
    "wake_queue": "attempts>=5 and due<clock_timestamp()-interval '7 days'",
    "worker_heartbeats": "seen<clock_timestamp()-interval '1 day'",
    "storage_samples": "day<current_date-400",
    "agent_memories": "agent is not null and expires<clock_timestamp()-interval '30 days'",
}
BATCH = 1000
LOCK = 17680525
EVERY = 3600
# What an accepted mission no longer needs: tool input and output, and the code between
# the first draft and the version that a person decided on. Order matters for references.
PURGED = {
    "workspace_checks": """select c.* from workspace_checks c join workspaces w
        on w.room=c.room and w.id=c.workspace
        where c.room=%s and w.state<>'open' and c.number<>w.head""",
    "workspace_revisions": """select r.* from workspace_revisions r join workspaces w
        on w.room=r.room and w.id=r.workspace
        where r.room=%s and w.state<>'open' and r.number<>w.head""",
    "tool_executions": """select x.* from tool_executions x where x.room=%s and x.state in
        ('completed','failed','rejected','cancelled')""",
}
KEYS = {
    "workspace_checks": ("room", "id"),
    "workspace_revisions": ("room", "workspace", "number"),
    "tool_executions": ("room", "id"),
}


def settings():
    """Days to keep history, and where its archive goes. Zero keeps it."""
    days = os.getenv("MESH_KEEP_HISTORY_DAYS", "0")
    if not re.fullmatch(r"\d{1,5}", days):
        raise ValueError("MESH_KEEP_HISTORY_DAYS must be a number of days.")
    folder = os.getenv("MESH_ARCHIVE_DIR", "")
    if int(days) and not folder:
        raise ValueError("Removing history needs MESH_ARCHIVE_DIR.")
    return int(days), Path(folder) if folder else None


def remove_temporary(connect):
    """Small transactions, so no request waits for a long cleanup."""
    removed = {}
    for table, condition in REMOVED.items():
        removed[table] = 0
        while True:
            with connect() as db:
                count = db.execute(
                    f"""delete from {table} where ctid=any(array(
                        select ctid from {table} where {condition} limit {BATCH}
                        for update skip locked))"""
                ).rowcount
            removed[table] += count
            if count < BATCH:
                break
    return removed


def finished(db, days, room=None):
    """Sandboxes whose mission a person accepted long ago, with nothing left to do."""
    return [
        row[0]
        for row in db.execute(
            """select m.room from primary_missions m where m.accepted_revision=m.revision
            and (%s::bigint is null or m.room=%s)
            and not exists(select 1 from work_tasks t where t.room=m.room
              and t.status not in ('completed','cancelled'))
            and not exists(select 1 from agent_runs a where a.room=m.room
              and a.state=any(%s))
            and not exists(select 1 from workspaces w where w.room=m.room and w.state='open')
            and not exists(select 1 from work_events e where e.room=m.room
              and e.created>clock_timestamp()-%s*interval '1 day') order by m.room""",
            (room, room, list(UNFINISHED), days),
        )
    ]


def plain(value):
    return (
        "\\x" + bytes(value).hex() if isinstance(value, bytes | memoryview) else value
    )


def write_archive(folder, room, tables):
    """Write rows to a new private file and make sure they are on the disk."""
    folder = folder / f"sandbox-{room}"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"history-{datetime.now(UTC):%Y%m%dT%H%M%S%f}.jsonl.gz"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(handle, "wb") as target:
        with gzip.open(target, "wt", encoding="utf-8") as output:
            for table, rows in tables.items():
                for row in rows:
                    entry = {name: plain(value) for name, value in row.items()}
                    line = json.dumps({"table": table, "row": entry}, default=str)
                    output.write(line + "\n")
        target.flush()
        os.fsync(target.fileno())
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    parent = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    return path, digest


def purge(db, room, days, folder):
    """Archive and remove the history of one accepted mission in one transaction."""
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb

    # The lock and the second look: somebody may have reopened the mission meanwhile.
    if not db.execute("select 1 from rooms where id=%s for update", (room,)).fetchone():
        return None
    if not finished(db, days, room):
        return None
    with db.cursor(row_factory=dict_row) as rows:
        tables = {
            table: rows.execute(query, (room,)).fetchall()
            for table, query in PURGED.items()
        }
    if not any(tables.values()):
        return None
    path, digest = write_archive(folder, room, tables)
    for table, found in tables.items():
        keys = KEYS[table]
        match = " and ".join(f"{key}=%s" for key in keys)
        with db.cursor() as cursor:
            cursor.executemany(
                f"delete from {table} where {match}",
                [tuple(row[key] for key in keys) for row in found],
            )
    db.execute(
        """delete from code_blobs where room=%s and sha not in (
            select f.value from project_versions v, jsonb_each_text(v.tree) f where v.room=%s
            union select f.value from workspace_revisions r, jsonb_each_text(r.tree) f
            where r.room=%s)""",
        (room, room, room),
    )
    counts = {table: len(found) for table, found in tables.items()}
    db.execute(
        "insert into audit(room,actor,action) values(%s,'system:retention','history.archived')",
        (room,),
    )
    db.execute(
        """insert into work_events(room,task,actor,kind,payload)
        values(%s,null,'system:retention','history.archived',%s)""",
        (room, Jsonb({"file": path.name, "sha256": digest, "rows": counts})),
    )
    return {"room": room, "file": str(path), "sha256": digest, "rows": counts}


def sizes(db):
    """Rows are the database's own estimate, so this never reads the tables."""
    return {
        name: (max(int(rows), 0), int(size))
        for name, rows, size in db.execute(
            """select c.relname,c.reltuples,pg_total_relation_size(c.oid) from pg_class c
            join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='public' and c.relkind='r' order by 1"""
        )
    }


def sample(db):
    for name, (rows, size) in sizes(db).items():
        db.execute(
            """insert into storage_samples(name,rows,bytes) values(%s,%s,%s)
            on conflict(day,name) do update set rows=excluded.rows,bytes=excluded.bytes""",
            (name, rows, size),
        )


def report(db, days=30):
    """Size and growth of every table, largest first."""
    before = dict(
        db.execute(
            """select distinct on (name) name,bytes from storage_samples
            where day>=current_date-%s::int order by name,day""",
            (days,),
        ).fetchall()
    )
    return [
        {
            "table": name,
            "class": KIND.get(name, "unclassified"),
            "rows": rows,
            "bytes": size,
            "growth": size - before.get(name, size),
        }
        for name, (rows, size) in sorted(
            sizes(db).items(), key=lambda item: -item[1][1]
        )
    ]


def tidy(connect):
    """One round of cleanup. Another process doing the same makes this one leave."""
    days, folder = settings()
    result: dict = {"removed": {}, "archived": []}
    with connect() as guard:
        if not guard.execute("select pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
            return result
        guard.commit()  # Keep the lock, not a transaction.
        result["removed"] = remove_temporary(connect)
        if days and folder:
            with connect() as db:
                rooms = finished(db, days)
            for room in rooms:
                with connect() as db:
                    if done := purge(db, room, days, folder):
                        result["archived"].append(done)
        with connect() as db:
            sample(db)
    return result


class Schedule:
    """Runs a round every hour. A failure is reported and tried again an hour later."""

    def __init__(self):
        self.due = 0.0

    def run(self, connect):
        if time.monotonic() < self.due:
            return None
        self.due = time.monotonic() + EVERY
        try:
            return tidy(connect)
        except (psycopg.Error, OSError, ValueError) as error:
            LOG.error("Cleanup did not finish: %s", type(error).__name__)
            return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["report", "run"])
    parser.add_argument("data", type=Path, nargs="?", help="Embedded data directory")
    parser.add_argument("--days", type=int, default=30, help="Period for growth")
    chosen = parser.parse_args()
    secret_files.load()
    url = os.getenv("DATABASE_URL", "")
    if bool(url) == bool(chosen.data):
        parser.error("Set DATABASE_URL, or name the embedded data directory.")

    with local(chosen.data) if chosen.data else nullcontext(url) as address:
        if chosen.action == "run":
            print(json.dumps(tidy(lambda: psycopg.connect(address)), indent=1))
            return
        with psycopg.connect(address) as db:
            rows = report(db, chosen.days)
        for row in rows:
            print(
                f"{row['bytes'] / 2**20:10.1f} MiB {row['growth'] / 2**20:+9.1f} "
                f"{row['rows']:>10} rows  {row['table']}  ({row['class']})"
            )


if __name__ == "__main__":
    main()
