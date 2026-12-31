# Autonomous workplace verification

The M25–M31 preview extends the existing modular monolith. FastAPI and the protected room gateway still authenticate the caller. PostgreSQL owns runs, checkpoints, receipts, budgets, proposals, evidence and artifact state. The browser only submits commands and reads room events or snapshots.

## Architecture changes

| Area | Implementation |
|---|---|
| Agent runtime | [Agent runs](../agents/agent_runs.py) validate human controls. [Agent runtime](../agents/agent_runtime.py) advances bounded actions using existing work leases, provider adapters and usage accounting. |
| Orchestration | [Planner and team dispatch](../missions/orchestration.py) use the existing generation queue, proposal inbox and task graph. |
| Knowledge and routing | [Knowledge review and search](../knowledge/knowledge_index.py) extend file evidence and versioned retrieval. [Model routing](../agents/model_router.py) and the [tool catalog](../agents/tool_catalog.py) use the configured agent profile and room policy. |
| Artifact verification | [Artifact checks](../missions/artifact_checks.py) run immutable, explicitly authorized inputs through [fixed profiles](../agents/execution_profiles.py). Human acceptance rechecks the latest cited knowledge and required artifact receipts. |
| Frontend | The [office](../web/static/office.js) uses existing authenticated APIs and resumable mission events. Detailed editing remains available through the existing mission, membership and team tools. |
| Operations | [Worker service](../worker_service.py) uses the [same dispatcher](../agents/worker_runtime.py) as the API's embedded worker. [Heartbeats](../agents/worker_status.py) and the [WebSocket admission gate](../security/websocket_access.py) provide operational visibility and browser-origin checks. |

Schema revisions 11–15 add agent runs and per-step usage, planning requests, knowledge assessments and vectors, artifact checks, and worker heartbeats. Changes are additive. [Runtime APIs](runtime.md) · [Deployment and recovery](deployment.md)

## Acceptance coverage

| Capability | Test | Result | Limits |
|---|---|---|---|
| Single-agent mission | Runtime tool, clarification and review integration | Exercised end to end | Scripted provider output drives the real worker and database. |
| Multi-agent mission | Planner, parallel work, dependent review | Exercised end to end | Scripted provider output and synthetic inputs. |
| Tool execution | Tool authorization and immutable artifact check | Exercised locally | Built-in checks run locally. Container command constraints are checked separately from actual toolchain execution. |
| Human intervention | Run controls, question and result review | Exercised through API and Chromium | The action after an in-flight call is applied at its next fenced checkpoint. |
| Knowledge reuse | Shared evidence retrieval, similarity and source review | Exercised locally | Semantic lookup uses operator-supplied vectors. |
| Worker recovery | Two worker processes, expired leases, backup and restore | Exercised with one local database | Second-physical-host recovery is unverified. |
| Authorization | Room isolation, browser origins and credential response tests | Exercised locally | Independent security review remains a release gate. |
| Token accounting | Reservation, usage settlement and reconciliation | Exercised with synthetic receipts | Actual invoices and quality/cost comparisons need a separately budgeted trial. |
| External agents | Mixed missions, hostile worker reports, restart and restore | Exercised with scripted agents, and with real Claude Code and Codex | See the [milestone status](archive/external-agents-status.md) for real runs that are outstanding. |
| Multilingual work | German/English fixture, language-aware routing, Python check and TypeScript SDK build | Exercised in separate local checks | Autonomous translation quality and a single live cross-toolchain mission are unverified. |
| Multiple sandboxes | Cross-room denial and existing integration fixtures | Exercised locally | Public remote operation and sustained mixed workloads are unverified. |

Ordinary verification uses synthetic model responses. To run one explicitly budgeted live adapter smoke check, set `MESH_LIVE_PROVIDER` and `MESH_LIVE_MODEL`, then run `python -m pytest -q tests/test_live_providers.py`. Hosted checks also require the selected provider key and `MESH_LIVE_ALLOW_PAID=1`. The smoke check sends a fixed short prompt with a 64-token output limit.

The execution adapter covers checks on a single authorized artifact. General repository editing and builds, unrestricted tools, native provider function calling, cross-sandbox agent identity and hosted autonomous quality benchmarks remain future work.
