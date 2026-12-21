# CostraMesh · AI developer handoff

**Checkpoint** — Local previews through M14 are on main. Read [the M13 audit](docs/design/m13.md), [M14 membership guide](docs/membership.md) and [the project summary](docs/project-summary.md) for product intent, delivery evidence and remaining work. This file is a continuation guide, not authorization to start a new milestone or publish anything.

## First ten minutes

1. Read [AGENTS.md](AGENTS.md), [README](README.md), [core design](docs/design/m0.md) and [wire contract](spec/v0.1.md). Check for newer instructions and commits. The blueprint is a proposal. Prefer current code, tests and published interface behavior when establishing the baseline.
2. Run `git status -sb`, `git log -8 --oneline` and `git remote -v`. Preserve the owner's changes. The reference remote is [SalahHassani/costramesh](https://github.com/SalahHassani/costramesh).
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
| Browser | [index.html](index.html), [workspace.css](workspace.css), [workspace.js](workspace.js), [missions.js](missions.js), [peers.js](peers.js), [release.html](release.html). Plain HTML and JavaScript. Keep the existing five-node diamond branding and mobile layout. |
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

## Verification and release limits

Run the [README checks](README.md#verify) before delivery. The [preview guide](docs/team-tools.md) covers M7–M12 and the remaining integration work. Check GitHub Actions separately.

- [Coding](docs/coding.md) uses `coding.py`, `git_fixture.py` and `coding.js`. Operator tools are under `bridges/`. The local clone test runs offline. Container checks were blocked by Podman user-namespace permissions. Live PR creation remains unverified.
- Team tools use `studio.py`, `circles.py`, `efficiency.py` and `studio.js`. Read the [topic threat model](docs/private-topics.md) before changing membership, storage or recovery.
- Verify Compose startup, second-host restore, independent clients and sustained workloads before release. Review permissions, key custody and provider spending controls independently. The [release guide](docs/release.md) tracks the operational limits.
