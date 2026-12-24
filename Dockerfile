FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && apt-get clean
WORKDIR /app
COPY requirements.txt .
RUN python -m venv .venv && .venv/bin/pip install --no-cache-dir -r requirements.txt
COPY secret_files.py security.py api_state.py metrics.py sealing.py room.js release.js capabilities.py agent_memory.py shared_memory.py redaction.py audit_chain.py footprint.py control_room.py scheduling.py handover.py contracts.py templates.py template_library.py recovery.py doctor.py efficiency.py evaluation.py events.py circles.py studio.js studio.py server.py example.py deliverable.py coding.py git_fixture.py wake.py task_stream.py federation.py schema.py missions.py mission_log.py vault.py outbound.py signing.py grants.py invitations.py membership.py membership.js mission_workspace.js office.css office.js office_memory.js office_trail.js office_control.js office_missions.js office_tasks.js office_admin.js charts.js access_control.py agent_registry.py agent_actions.py agent_contract.py agent_messages.py teamwork.py tool_runtime.py workspaces.py operations.py lifecycle.py ledger.py gateway.py model_router.py tool_catalog.py agent_runs.py agent_runtime.py artifact_checks.py execution_profiles.py orchestration.py conversations.py knowledge.py knowledge_index.py planning.py coordination.py generation.py context_builder.py usage.py analytics.py worker_runtime.py worker_service.py worker_status.py websocket_access.py isolated_tools.py languages.py model_adapters.py tasks.py resources.py plugins.py chat_turns.py chat.js theme.css collaboration.py coding.js peers.js missions.js workspace.js workspace.css release.html index.html ./
# PostgreSQL needs a named account to prove a backup in a temporary database.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mesh
USER 10001
CMD [".venv/bin/uvicorn","server:app","--host","0.0.0.0","--port","8787","--ws-max-size","65536","--timeout-graceful-shutdown","20"]
