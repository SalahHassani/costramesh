"""Bring a new, empty test database back to an earlier schema revision."""

from psycopg.errors import DeadlockDetected

# What each revision added. Tables with references to others come first.
ADDED = {
    63: "drop table briefs; alter table rooms drop column share_learning",
    62: "alter table task_changes drop column publish_to",
    61: "drop table agent_notes,mcp_seen",
    60: "drop table goal_checks,file_text",
    55: """alter table task_changes drop column publish_state,drop column publish_by,
        drop column publish_attempts""",
    54: "drop table mission_receipts",
    53: "drop table worker_trust",
    52: "alter table task_changes drop column redacted,drop column pull_url,drop column pull_error",
    51: "drop table task_changes",
    50: """alter table chat_turns drop column waiting, drop constraint chat_turns_mode_check,
        add constraint chat_turns_mode_check check(mode in ('everyone','only','quiet'))""",
    49: """drop function mesh_remove_expired(), mesh_close_room(bigint,text);""",
    48: "drop table temp_rights",
    47: "drop table passkeys,web_sessions,recovery_codes,passkey_challenges,passkey_confirmed",
    46: "alter table chat_turns drop column daily_limit,drop column day,drop column day_used",
    45: "drop table chat_tasks",
    44: "drop table connect_codes",
    43: "drop table chat_turns,chat_agents",
    42: "drop table mesh_history",
    41: """drop trigger reopen_with_task on work_tasks; drop function reopen_with_task;
        drop trigger reopen_mission on primary_missions; drop function reopen_mission;
        drop table mission_acceptances""",
    40: """drop trigger unaccept_dependents on work_tasks; drop function unaccept_dependents;
        drop function inputs_ready; drop function inputs_accepted;
        update work_tasks set body=body-'inputs'""",
    39: "alter table usage_records drop column reserved_requests",
    # close_attempt keeps its new body: revision 31 drops it, and it names model_calls.
    38: "drop table model_calls",
    37: """drop trigger reopen_task on work_tasks; drop function reopen_task;
        alter table work_tasks drop column accepted;
        alter table agent_reviews drop column requirements,drop column checks,drop column limitations;
        alter table workspace_revisions drop column parent,drop column base,drop column merged;
        alter table project_versions drop column receipt""",
    36: """drop table audit_checkpoints; drop trigger append_only on work_events; drop function event_kept;
        drop trigger write_chain on work_events; drop trigger write_chain on security_events;
        drop trigger write_chain on audit;
        drop function chain_work_events,chain_security_events,chain_audit;
        drop function audit_text(work_events); drop function audit_text(security_events);
        drop function audit_text(audit); drop index audit_order; drop index work_event_task;
        alter table work_events drop column digest,drop column hash;
        alter table security_events drop column hash; alter table audit drop column id,drop column hash""",
    # The team memories were copied and not moved, so the earlier form still has them.
    35: """drop view shared_memory_now;
        drop table shared_memory_decisions,shared_memory_policies;
        drop function shared_memory_hash; drop table shared_memories;
        drop function shared_memory_added,shared_memory_kept""",
    34: """drop trigger stamp_event on work_events; drop function stamp_event;
        drop function tell_processes cascade;
        delete from work_events e where not exists(select 1 from primary_missions m where m.room=e.room);
        alter table work_events drop constraint work_events_room_fkey,
          add constraint work_events_room_fkey foreign key(room) references primary_missions on delete cascade,
          drop column version,drop column mission,drop column source,drop column source_kind""",
    33: "drop table request_limits,api_sessions,api_processes",
    # The digests of owner tokens stay, because the tokens cannot be brought back.
    32: """drop table security_events; drop trigger append_only on audit;
        drop function security_record cascade; drop function append_only cascade""",
    31: """drop table usage_policies; drop index usage_record_step; drop trigger close_attempt on agent_run_steps;
        drop trigger close_attempt on generation_runs; drop function close_attempt;
        delete from usage_limits where scope in ('task','provider') or num_nonnulls(tokens,amount_usd)=0;
        alter table usage_limits drop column seconds,drop column attempts,drop column requests,
          drop constraint usage_limits_scope_check,
          add constraint usage_limits_scope_check check(scope in ('mission','agent','worker')),
          add constraint usage_limits_check check(tokens is not null or amount_usd is not null);
        delete from usage_records where runtime='native' and not settled;
        alter table usage_records drop column task,drop column provider,drop column reserved_tokens,
          drop column reserved_usd,drop column estimate,drop column requests,
          drop column most_seconds,drop column state,drop column closed""",
    30: "drop table mission_templates",
    29: "alter table gateway_credentials drop column share",
    28: "drop table agent_memory_versions,agent_memories",
    27: "drop table capability_proofs",
    26: "alter table run_artifacts drop column attempt",
    25: "drop table usage_records,provider_statements,usage_limits",
    24: "drop table storage_samples; drop index gateway_request_age",
    22: "drop table agent_questions",
    21: """drop table run_artifacts,gateway_requests,gateway_workers,gateway_credentials;
        alter table agents drop column paused""",
    20: """alter table primary_missions drop column halted,drop column accepted_revision,
        drop column accepted_by,drop column accepted_note""",
    19: """drop table workspace_checks,workspace_revisions,workspaces,project_versions,
        projects,code_blobs cascade""",
    18: "drop table registered_tools,tool_grants,tool_executions",
    17: """drop table agent_reviews,delegated_tasks,agent_delegations;
        alter table work_questions drop column agent,drop column run,drop column details""",
    16: """drop table message_recipients,message_envelopes;
        alter table conversations drop column purpose""",
}


def upgrade(store, revision):
    """Go back and come again, while a page stays open that a real upgrade would close."""
    with store.owner() as db:
        kept = [
            (table, db.execute(f"select * from {table}").fetchall())
            for table in ("api_processes", "api_sessions")
        ]
        back_to(db, revision)
    store.setup(store.owner_url)
    with store.owner() as db:
        for table, rows in kept:
            for row in rows:
                places = ",".join(["%s"] * len(row))
                db.execute(
                    f"insert into {table} values({places}) on conflict do nothing", row
                )


def back_to(db, revision, tries=5):
    """The server of the test still runs here, and its own queries can meet these locks.
    A real change of the schema happens while no server runs."""
    try:
        with db.transaction():
            for number, statements in ADDED.items():
                if number > revision:
                    db.execute(statements)
            db.execute("update mesh_schema set revision=%s", (revision,))
    except DeadlockDetected:
        if tries == 1:
            raise
        back_to(db, revision, tries - 1)


def make_old(db):
    """Move all events forty days back, which no part of the application can do."""
    db.execute("alter table work_events disable trigger append_only")
    db.execute("update work_events set created=now()-interval '40 days'")
    db.execute("alter table work_events enable trigger append_only")
