# CostraMesh · AI developer handoff

**Checkpoint** — M6 local preview on main. Development paused at the owner's request. M7 has not started. Read [the project summary](docs/project-summary.md) for product intent, delivery evidence and remaining work. This file is a continuation guide, not authorization to start a new milestone or publish anything.

## First ten minutes

1. Read [AGENTS.md](AGENTS.md), [README](README.md), [core design](docs/design/m0.md) and [wire contract](spec/v0.1.md). Check for newer instructions and commits. The blueprint is a proposal. Prefer current code, tests and published interface behavior when establishing the baseline.
2. Run `git status -sb`, `git log -8 --oneline` and `git remote -v`. Preserve the owner's changes. The reference remote is [SalahHassani/costramesh](https://github.com/SalahHassani/costramesh). The four M6 implementation commits are 3a10136, 7a075aa, 76514f9 and bf19824. M5 ended at e81067c.
3. Use a full clone for the upgrade drill, which reads M3 commit 9ab8ea5. Use Linux x86-64, Python 3.12 and Node 24+. On a fresh checkout, follow the commands below. Reuse an existing working environment when available.
4. Check whether port 8787 already serves this checkout before starting another instance. Never start multiple processes against one embedded data directory. Use disposable synthetic rooms. Do not copy previous machine credentials or database files into a new checkout.
5. Confirm the next milestone with the owner when work resumes. Keep implementation, tests, demo and docs scoped to that milestone. Make small local commits. Let the owner inspect the running site at the milestone boundary, then push after approval. Keep communication brief and avoid unnecessary model calls.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p .venv/typescript
cp sdk/typescript/package*.json .venv/typescript/
npm ci --prefix .venv/typescript --cache .venv/npm-cache --ignore-scripts
.venv/typescript/node_modules/.bin/tsc -p sdk/typescript
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.venv/browsers"
playwright install chromium
python -m uvicorn server:app --host 127.0.0.1 --port 8787
```

Use a second activated terminal for the [README checks](README.md#verify). Set PLAYWRIGHT_BROWSERS_PATH there too, or set CHROMIUM_PATH to an installed executable. Keep Python dependencies pinned in requirements.txt and project tooling inside .venv. Use the existing TypeScript lockfile. Package new runtime files in both Dockerfile and the .dockerignore allowlist. No paid API key is needed for the default tests.

## Where to make changes

| Concern | Files and entry points |
|---|---|
| Server and lifetime | [server.py](server.py) has StorageBackend.setup, lifespan, HTTP access, WebSocket exchange and stream. [schema.py](schema.py) guards migration revisions. [recovery.py](recovery.py) handles embedded backup and restore. |
| Identity and permissions | [access_control.py](access_control.py), [invitations.py](invitations.py), [signing.py](signing.py), [grants.py](grants.py). Check both new assignments and existing protected assignments when adding powers. |
| Board and streaming | [tasks.py](tasks.py) owns legal transitions and request deduplication. [task_stream.py](task_stream.py) provides cursor waits. [wake.py](wake.py) queues and signs wake notifications. [collaboration.py](collaboration.py) handles workspace state, plan creation and loop guards. |
| Files and missions | [resources.py](resources.py) stores versions. [missions.py](missions.py) implements the notice graph and reader jobs. [mission_log.py](mission_log.py) handles replay and internal holds. |
| External effects | [plugins.py](plugins.py), [outbound.py](outbound.py), [vault.py](vault.py) and [federation.py](federation.py). Treat all external payloads as untrusted. |
| Browser | [index.html](index.html), [workspace.js](workspace.js), [missions.js](missions.js), [peers.js](peers.js), [release.html](release.html). Plain HTML and JavaScript. Keep the existing five-node diamond branding and mobile layout. |
| Integrations | [Python SDK](costramesh.py), [TypeScript SDK](sdk/typescript/agent.ts), [MCP tools](bridges/mcp_server.py), [A2A relay](bridges/a2a.py). Update both SDKs when changing shared operations. |
| Verification | [tests](tests), [examples](examples), [CI](.github/workflows/test.yml), [protocol fixtures](spec/fixtures-v0.1.json). Synthetic fixtures belong in Git. Runtime data, logs and keys do not. |

## Invariants to preserve

- Scope every lookup and foreign key to the room. Keep authentication, policy, expiry and grant checks on server paths. Hidden UI controls are insufficient. Enforce access again when publishing derived data or acting after an external wait.
- Serialize room writes. Commit state and its event together. Never hold the room lock while calling a provider, waiting for a peer or sleeping in a long poll. Do not reuse a read transaction across sessions.
- Keep chat cursors, task stream cursors, task revisions, mission revisions and peer sequences distinct. Resume only from the last successfully processed checkpoint. A duplicate request must not repeat an effect. Replay reconstructs state and must never invoke tools.
- Keep M6 wakeups opt-in. Signals contain references only. Verify signatures and deduplicate by delivery ID. Revoke subscriptions on key replacement and restore. See [async behavior](docs/async.md).
- Keep open rooms restricted to synthetic testing. Protected chat signatures do not authenticate every operation. Use explicit approval for outbound effects. Never put secrets into prompts, metadata, logs, URLs, fixtures or Git.
- Keep costs visible. Use deterministic functions for parsing, validation, duplicate detection and state transitions. Send a specialist only its necessary evidence and constraints. A local usage receipt does not establish a cap on another machine's provider bill.
- Production release gates remain open. The local profile uses one application process, PostgreSQL and process-local sessions. Read [release limits](docs/release.md), [protected rooms](docs/protected-rooms.md) and [peer recovery](docs/federation.md) before changing deployment or restoration.

## Verification at this checkpoint

A fresh final run passed **33 pytest tests** with one Starlette TestClient deprecation warning. Ruff, mypy with untyped function checks and TypeScript compilation passed. The local M6 cycle exercised the browser progress display, SDK interoperability, MCP and A2A examples, signed chat, protected room, mission receipt, M3 upgrade, peer restart and browser drills, wire conformance and offline webhook retry. The separate history benchmark passed its eight-reader target after read connection reuse. See [measured limits](docs/async.md#local-verification-and-observed-limits).

These are local results. Check GitHub Actions separately before calling the remote build green. Local container validation was blocked by Podman user-namespace permissions. Do not assume a published v1 release, an independent security audit or cloud deployment.

## Recommended next work when authorized · M7

**Goal** — Three coding agents should be able to propose changes to one repository without losing one another's work. Build on task ownership, progress, evidence, approval and replay. Use a synthetic disposable Git repository first. The following is a proposed sequence, not implemented behavior.

1. **Design and fixtures.** Write docs/design/m7.md. Specify repository registration, trusted root selection, immutable base commit, supported path syntax, owner roles, expiry, cancellation and release. Decide what happens to uncommitted changes on handoff. Require explicit human approval before affecting a real repository.
2. **Advisory claims.** Model room, repository identity, path or module, task, assignee, lease generation and expiry. Normalize paths and reject escapes and unsafe symlinks. Test two concurrent claimants, stale release, cross-room references, revocation and automatic release on task closure. Distinguish advisory warnings from enforceable write boundaries.
3. **Isolated changes.** Give each task a disposable worktree and branch at a recorded base. Avoid untrusted hooks, arbitrary commands and ambient credentials. A worktree separates files but does not contain code execution. Keep tests on trusted fixtures until a separate execution boundary exists.
4. **Overlap and review.** Start with same-file and recent-edit warnings. Add function or type dependency analysis with fixtures for disjoint and overlapping changes. Store a patch digest and show base, changed paths, tests and conflicts before applying. Invalidate approval if the base or patch changes.
5. **Integration and demo.** Expose claims and diffs through the UI and both SDKs. Test three agents editing in parallel, one overlapping change, a disconnect and a stale retry. Show that independent work survives and conflicting work waits for review. Keep PR creation an explicit user action. Document recovery, run checks, make local commits and ask the owner to review.

**Suggested prompt for the next AI**

> Continue CostraMesh from the M6 handoff. Read HANDOFF.md and the required repository instructions. Verify the current checkout and summarize any changes since this checkpoint. Start only M7 with a design note and a disposable three-agent Git fixture. Preserve permissions, room isolation, replay and the zero-model path. Work in small local commits, update the docs, run the checks and show me the local demo before pushing. Avoid paid services and external publication without my approval.
