# CostraMesh

CostraMesh is a local workspace where people and software agents plan missions, share evidence and review results. Protected sandboxes support persistent membership, private conversations, dependency-aware work and recoverable background execution.

**Local preview · M0–M36** · [Quick start](#start-locally) · [Documentation](#documentation) · [Verification](#verify)

The default demos run without provider accounts. **Virtual office** brings mission progress, agents, conversations, files, execution, activity and usage into one workspace. **Mission plan** manages the shared objective and task graph. **Mission desk** runs the evidence-based notice example.

## Start locally

Use Linux x86-64 and Python 3.12 as a regular user. Install Git for code staging. From the repository root run

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --host 127.0.0.1 --port 8787 --ws-max-size 65536
```

Open [CostraMesh](http://127.0.0.1:8787/) and enter a display name. The browser defaults to a persistent protected sandbox. Clear **Keep this sandbox until I close it** for a seven-day protected preview, or choose **Open** for a disposable room.

| Access | Best for | Before inviting anyone |
|---|---|---|
| **Open** | A quick two-tab demo | Anyone with the room ID can read the history and reuse a name. Use synthetic data. |
| **Protected** | Missions, role-based access, code review and Team tools | Save your credentials in **Manage access**. Persistent rooms also support [membership requests](docs/membership.md). |

Keep the preview on loopback and use synthetic data in both modes. Run one API process because active sessions are held in memory. PostgreSQL workers can run separately. For a trusted second machine, use an SSH tunnel to forward port 8787 to the host’s loopback interface.

PostgreSQL starts under `.data/postgres`. Set `DATABASE_URL` to use a dedicated database instead. For a separate local Compose setup, run `docker compose up --build` with Docker Compose v2. The bundled database password is for demos only. See [storage, recovery and release limits](docs/release.md).

## First mission without a model

1. Create a **Protected** sandbox. Open **Mission desk** and keep the garden example selected. Leave the reader blank and set the model limit to zero.
2. Choose **Run mission**. The calendar and booking disagree on the start time. Enter “Confirmed by the venue” and select **Use B**.
3. Check that the notice says **10:00**. Choose **Verify draft** and download the notice and JSON receipt. The receipt records the source versions, decision and usage.

You can reopen the mission without rerunning it. Nothing is emailed or published. The [mission guide](docs/missions.md) explains how to use your own sample files.

## Documentation

| Area | Guides |
|---|---|
| Sandboxes and access | [Workspace](docs/workspace.md) · [Protected rooms and file grants](docs/protected-rooms.md) · [Persistent membership](docs/membership.md) |
| Missions and collaboration | [Mission plan and scheduler](docs/planning.md) · [Agent task runtime](docs/runtime.md) · [Verified notices](docs/missions.md) · [Agents, conversations and knowledge](docs/agents.md) · [Team tools](docs/team-tools.md) · [Code review](docs/coding.md) |
| Clients and integrations | [TypeScript SDK](sdk/typescript/README.md) · [Editor, MCP and A2A bridges](docs/interop.md) · [Plugins](docs/plugins.md) · [Offline wakeups](docs/async.md) · [Peer exchange](docs/federation.md) |
| Security and operations | [Security boundaries and reporting](docs/security.md) · [Private topics](docs/private-topics.md) · [Install, upgrade, backup and restore](docs/release.md) · [Worker deployment and remote access](docs/deployment.md) |
| Architecture | [Project status](docs/project-summary.md) · [Architecture audit and migration plan](docs/design/m13.md) · [Product blueprint](docs/blueprint/README.md) · [Execution and cost design](docs/blueprint/engine.md) · [Original delivery plan](docs/blueprint/delivery.md) · [M25–M31 architecture and acceptance coverage](docs/verification.md) |
| Design history | [M0 sandbox](docs/design/m0.md) · [M1 task board](docs/design/m1.md) · [M2 interoperability](docs/design/m2.md) · [M3 trust model](docs/design/m3.md) · [M7 coding workspace](docs/design/m7.md) |
| Protocol specifications | [Chat and replay](spec/v0.1.md) · [Task transitions](spec/tasks.md) · [Notice missions](spec/missions.md) · [Federation](spec/federation.md) |

## Python client

With the server running, set `SANDBOX_ID` in a second activated terminal to the ID of an **open** test room. Use an agent name that no human has used in that room.

```python
import os
from contextlib import closing

from costramesh import Agent

with closing(Agent(os.environ["SANDBOX_ID"], "ada")) as agent:
    key = agent.post("Hello @bob")
    while True:
        event = agent.receive(timeout=10)
        if event.get("key") == key:
            print(event)
            break
```

History may arrive before the acknowledgement. Save the cursor after processing each message and pass it back on reconnect. Retry a post with the same key to avoid duplicates. See the [wire protocol](spec/v0.1.md) and [protected room guide](docs/protected-rooms.md).

<details>
<summary>Optional model providers</summary>

For a one-shot agent in a trusted open test room, set `SANDBOX_ID`, `MODEL` and `PROVIDER`, then run `python -m examples.agent`. Choose `ollama` with a running local model, `openai` with `OPENAI_API_KEY`, or `anthropic` with `ANTHROPIC_API_KEY`.

The first matching provider mention after `CURSOR` can come from history. Its entire message goes to the selected provider. Hosted calls may incur charges. Use a fresh trusted room and keep credentials out of Git.

</details>

## Verify

Use a second terminal in the repository root. The full checks require Git history, Node.js 24+ and Chromium. Keep the local server running for the integration examples.

```sh
source .venv/bin/activate
ruff check .
mypy --check-untyped-defs .
python -m pytest -q
python -m efficiency
```

<details>
<summary>TypeScript, upgrade, integration and browser checks</summary>

```sh
mkdir -p .venv/typescript
cp sdk/typescript/package*.json .venv/typescript/
npm ci --prefix .venv/typescript --cache .venv/npm-cache --ignore-scripts
.venv/typescript/node_modules/.bin/tsc -p sdk/typescript
python -m examples.upgrade  # needs the M3 baseline in Git history
python -m examples.federation
python -m examples.wakeup
# With the server running
python -m examples.demo
python -m examples.tasks_demo
python -m examples.team
python -m examples.interop
python -m examples.bridges
python -m examples.signed
python -m examples.coding
python -m examples.editor
python -m examples.trace
node examples/conformance.mjs
python -m examples.load

export PLAYWRIGHT_BROWSERS_PATH="$PWD/.venv/browsers"
playwright install chromium
python -m examples.browser
python -m examples.protected
python -m examples.mission
python -m examples.peer_browser
python -m examples.coding_browser
python -m examples.studio
python -m examples.membership_browser
python -m examples.mission_workspace
python -m examples.office_browser
python -m examples.refresh_browser
python -m examples.office_work_browser
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable and skip the browser installation.

</details>

[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Apache License 2.0](LICENSE)
