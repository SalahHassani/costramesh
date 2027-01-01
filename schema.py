"""Transactional migrations. Revision 1 is the unversioned M3 baseline."""

import lifecycle
from agents import (
    agent_messages,
    agent_registry,
    agent_runs,
    capabilities,
    chat_turns,
    connect,
    conversations,
    gateway,
    generation,
    isolated_tools,
    ledger,
    rights,
    roster,
    tool_runtime,
    usage,
    worker_runtime,
    worker_status,
)
from core import api_state, events
from core.app_role import SCHEMA
from knowledge import agent_memory, knowledge_index, resources, shared_memory
from knowledge import entries as knowledge
from missions import (
    agreements,
    artifact_checks,
    brief,
    coordination,
    extensions,
    live_view,
    operations,
    orchestration,
    planning,
    receipts,
    repositories,
    teamwork,
    templates,
    workspaces,
)
from security import audit_chain, membership, passkeys, trust
from security import events as security

VERSION = 63

# Removing a sandbox reaches these rows by several paths, in no fixed order. The checks
# stay immediate, except in a transaction that removes a sandbox.
REMOVAL = {
    "agents": "agents_room_worker_fkey",
    "agent_runs": "agent_runs_room_actor_fkey",
    "artifact_checks": "artifact_checks_room_actor_fkey",
    "knowledge_entries": "knowledge_entries_room_challenges_fkey",
    "mission_planning_requests": "mission_planning_requests_room_proposal_fkey",
    "work_leases": "work_leases_room_actor_fkey",
    "work_tasks": "work_tasks_room_owner_fkey",
}


def remove_rooms(db, condition, values=()):
    """Delete sandboxes with everything in them. References are checked at commit."""
    db.execute("set constraints all deferred")
    db.execute("delete from rooms where " + condition, values)


def begin(db):
    db.execute("select pg_advisory_xact_lock(17680524)")
    if db.execute("select to_regclass('mesh_restore_pending')").fetchone()[0]:
        raise RuntimeError("Incomplete restore. Keep this database offline.")
    db.execute("""create table if not exists mesh_schema(
        singleton boolean primary key default true check(singleton),
        revision integer not null check(revision>0))""")
    row = db.execute("select revision from mesh_schema").fetchone()
    if row and row[0] > VERSION:
        raise RuntimeError("Newer database schema. Upgrade CostraMesh first.")
    return row[0] if row else 0


def migrate(db, previous):
    if previous == 0:
        db.execute("insert into mesh_schema(revision) values(1)")
    if previous < 2:
        db.execute("""
            create index mesh_message_replay on messages(room,id);
            create index mesh_mission_list on missions(room,owner,created desc);
            update mesh_schema set revision=2
        """)
    if previous < 3:
        db.execute(membership.SCHEMA)
        db.execute("update mesh_schema set revision=3")
    if previous < 4:
        db.execute(agent_registry.SCHEMA)
        db.execute("update mesh_schema set revision=4")
    if previous < 5:
        db.execute(conversations.SCHEMA)
        db.execute(knowledge.SCHEMA)
        db.execute("update mesh_schema set revision=5")
    if previous < 6:
        db.execute(planning.SCHEMA)
        db.execute("update mesh_schema set revision=6")
    if previous < 7:
        db.execute(coordination.SCHEMA)
        db.execute("update mesh_schema set revision=7")
    if previous < 8:
        db.execute(generation.SCHEMA)
        db.execute("update mesh_schema set revision=8")
    if previous < 9:
        db.execute(usage.SCHEMA)
        db.execute("update mesh_schema set revision=9")
    if previous < 10:
        db.execute(worker_runtime.SCHEMA)
        db.execute(isolated_tools.SCHEMA)
        db.execute("update mesh_schema set revision=10")
    if previous < 11:
        db.execute(agent_runs.SCHEMA)
        db.execute("update mesh_schema set revision=11")
    if previous < 12:
        db.execute(orchestration.SCHEMA)
        db.execute("update mesh_schema set revision=12")
    if previous < 13:
        db.execute(knowledge_index.SCHEMA)
        db.execute("update mesh_schema set revision=13")
    if previous < 14:
        db.execute(artifact_checks.SCHEMA)
        db.execute("update mesh_schema set revision=14")
    if previous < 15:
        db.execute(worker_status.SCHEMA)
        db.execute("update mesh_schema set revision=15")
    if previous < 16:
        db.execute(agent_messages.SCHEMA)
        db.execute("update mesh_schema set revision=16")
    if previous < 17:
        db.execute(teamwork.SCHEMA)
        db.execute("update mesh_schema set revision=17")
    if previous < 18:
        db.execute(tool_runtime.SCHEMA)
        db.execute("update mesh_schema set revision=18")
    if previous < 19:
        db.execute(workspaces.SCHEMA)
        db.execute("update mesh_schema set revision=19")
    if previous < 20:
        db.execute(operations.SCHEMA)
        db.execute("update mesh_schema set revision=20")
    if previous < 21:
        db.execute(gateway.SCHEMA)
        db.execute("update mesh_schema set revision=21")
    if previous < 22:
        db.execute(teamwork.QUESTIONS)
        db.execute("update mesh_schema set revision=22")
    if previous < 23:
        for table, constraint in REMOVAL.items():
            db.execute(
                f"alter table {table} alter constraint {constraint} deferrable initially immediate"
            )
        db.execute("update mesh_schema set revision=23")
    if previous < 24:
        db.execute(lifecycle.SCHEMA)
        db.execute("update mesh_schema set revision=24")
    if previous < 25:
        db.execute(ledger.SCHEMA)
        db.execute("update mesh_schema set revision=25")
    if previous < 26:
        db.execute(gateway.ATTEMPTS)
        db.execute("update mesh_schema set revision=26")
    if previous < 27:
        db.execute(capabilities.SCHEMA)
        db.execute("update mesh_schema set revision=27")
    if previous < 28:
        db.execute(agent_memory.SCHEMA)
        db.execute("update mesh_schema set revision=28")
    if previous < 29:
        db.execute(gateway.SHARING)
        db.execute("update mesh_schema set revision=29")
    if previous < 30:
        db.execute(templates.SCHEMA)
        db.execute("update mesh_schema set revision=30")
    if previous < 31:
        db.execute(ledger.RESERVATIONS)
        db.execute("update mesh_schema set revision=31")
    if previous < 32:
        security.migrate(db)
        db.execute("update mesh_schema set revision=32")
    if previous < 33:
        db.execute(api_state.SCHEMA)
        db.execute("update mesh_schema set revision=33")
    if previous < 34:
        db.execute(events.SCHEMA)
        db.execute("update mesh_schema set revision=34")
    if previous < 35:
        db.execute(shared_memory.SCHEMA)
        db.execute(shared_memory.MOVE)
        db.execute("update mesh_schema set revision=35")
    if previous < 36:
        audit_chain.migrate(db)
        db.execute("update mesh_schema set revision=36")
    if previous < 37:
        db.execute(teamwork.CHECKS)
        db.execute(planning.ACCEPTED)
        db.execute(workspaces.LINEAGE)
        db.execute("update mesh_schema set revision=37")
    if previous < 38:
        db.execute(ledger.CALLS)
        db.execute("update mesh_schema set revision=38")
    if previous < 39:
        db.execute(ledger.PERMITS)
        db.execute("update mesh_schema set revision=39")
    if previous < 40:
        db.execute(planning.INPUTS)
        db.execute("update mesh_schema set revision=40")
    if previous < 41:
        db.execute(operations.DECISIONS)
        db.execute("update mesh_schema set revision=41")
    if previous < 42:
        db.execute(events.HISTORY)
        db.execute("update mesh_schema set revision=42")
    if previous < 43:
        db.execute(chat_turns.SCHEMA)
        db.execute("update mesh_schema set revision=43")
    if previous < 44:
        db.execute(connect.SCHEMA)
        db.execute("update mesh_schema set revision=44")
    if previous < 45:
        db.execute(roster.SCHEMA)
        db.execute("update mesh_schema set revision=45")
    if previous < 46:
        db.execute(chat_turns.DAILY)
        db.execute("update mesh_schema set revision=46")
    if previous < 47:
        db.execute(passkeys.SCHEMA)
        db.execute("update mesh_schema set revision=47")
    if previous < 48:
        db.execute(rights.SCHEMA)
        db.execute("update mesh_schema set revision=48")
    if previous < 49:
        db.execute(SCHEMA)
        db.execute("update mesh_schema set revision=49")
    if previous < 50:
        db.execute(chat_turns.WAITING)
        db.execute("update mesh_schema set revision=50")
    if previous < 51:
        db.execute(repositories.SCHEMA)
        db.execute("update mesh_schema set revision=51")
    if previous < 52:
        db.execute(repositories.PULLS)
        db.execute("update mesh_schema set revision=52")
    if previous < 53:
        db.execute(trust.SCHEMA)
        db.execute("update mesh_schema set revision=53")
    if previous < 54:
        db.execute(receipts.SCHEMA)
        db.execute("update mesh_schema set revision=54")
    if previous < 55:
        db.execute(repositories.CONFIRM)
        db.execute("update mesh_schema set revision=55")
    if previous < 56:
        db.execute("alter table rooms add column if not exists title text")
        db.execute("update mesh_schema set revision=56")
    if previous < 57:
        db.execute("""create table if not exists mcp_read(
            room bigint references rooms on delete cascade, key bytea,
            upto bigint not null, apart bigint[] not null default '{}',
            primary key(room,key))""")
        db.execute("update mesh_schema set revision=57")
    if previous < 58:
        db.execute(agreements.SCHEMA)
        db.execute("update mesh_schema set revision=58")
    if previous < 59:
        db.execute(extensions.SCHEMA)
        db.execute("update mesh_schema set revision=59")
    if previous < 60:
        db.execute(resources.TEXT)
        db.execute(coordination.GOAL_CHECKS)
        db.execute("update mesh_schema set revision=60")
    if previous < 61:
        db.execute(live_view.SCHEMA)
        db.execute("""create table if not exists mcp_seen(
            room bigint references rooms on delete cascade, name text,
            seen timestamptz not null default now(), primary key(room,name))""")
        db.execute("update mesh_schema set revision=61")
    if previous < 62:
        db.execute(repositories.PLACE)
        db.execute("update mesh_schema set revision=62")
    if previous < 63:
        db.execute(brief.SCHEMA)
        db.execute(
            "alter table rooms add column if not exists share_learning boolean"
            " not null default false"
        )
        db.execute("update mesh_schema set revision=63")


def rollback_indexes(db):
    if begin(db) != 2:
        raise RuntimeError("Expected schema revision 2")
    db.execute("""drop index mesh_message_replay;
        drop index mesh_mission_list;
        update mesh_schema set revision=1""")
