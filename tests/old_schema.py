"""Bring a new, empty test database back to an earlier schema revision."""

# What each revision added. Tables with references to others come first.
ADDED = {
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


def back_to(db, revision):
    for number, statements in ADDED.items():
        if number > revision:
            db.execute(statements)
    db.execute("update mesh_schema set revision=%s", (revision,))
