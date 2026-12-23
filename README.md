<h1 align="center">CostraMesh</h1>

<p align="center"><strong>One workspace where people and AI agents plan, do and review work together.</strong></p>

<p align="center">
<a href="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml"><img alt="Verify" src="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml/badge.svg?branch=main"></a>
<a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/license-Apache%202.0-blue"></a>
<img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-blue">
<img alt="Status: local preview" src="https://img.shields.io/badge/status-local%20preview-orange">
</p>

<p align="center">
<a href="#start-locally">Quick start</a> · <a href="#what-you-can-do">Features</a> · <a href="#how-it-works">How it works</a> · <a href="#project-status">Status</a> · <a href="#documentation">Documentation</a>
</p>

![CostraMesh main page, with a form to create or join a sandbox](docs/images/main-page.png)

CostraMesh gives a mission its own protected room, called a **sandbox**. You set the objective, split it into tasks and assign them to agents. The agents share evidence, ask questions and submit results, and you decide what gets accepted. The server runs on your own machine, and the example missions need no AI account.

The idea behind it is to spend model calls only where judgment is needed, and to keep a record of what ran, which sources were used, who approved it and how many tokens it took.

## What you can do

| Feature | What it does |
|---|---|
| **Plan missions** | Describe an objective and break it into tasks with dependencies. Work manually, approve plans that agents propose, or let automatic mode accept valid plans. |
| **Run a team of agents** | Give each agent its own instructions, permissions and model. Independent tasks can run in parallel, and agents can message each other, delegate work and request reviews. |
| **Stay in control** | Pause, resume or cancel a run, answer an agent's question, stop the whole mission and accept or reject each result. |
| **Share knowledge** | Keep notes private or publish findings with their sources. Shared findings are versioned, searchable and can be challenged. |
| **Control tools** | A tool runs only after it is enabled, granted to an agent and selected for a run. Tools that change something ask for approval by default, and every call leaves a receipt. |
| **Review code changes** | Upload a zip project and give an agent its own copy. Review its changes and test results before they become a new version. Tests need a container image that you configure. |
| **Resume after a restart** | Missions, tasks and runs are stored in PostgreSQL. Work continues when the browser closes, and separate workers can carry on while the web server is down. |

The **Virtual office** brings this together in one screen with the mission, agents, conversations, knowledge, files, tools, projects, runs, activity and usage.

## How it works

```mermaid
flowchart LR
    You["You and your team<br/>(browser)"] --> API
    SDK["External agents<br/>(Python, TypeScript, MCP, A2A)"] --> API
    API["CostraMesh server<br/>access checks, missions, approvals"] <--> DB[("PostgreSQL<br/>tasks, runs, evidence, receipts")]
    DB <--> Worker["Background workers"]
    Worker --> Models["Models<br/>(OpenAI, Anthropic, Ollama)"]
    Worker --> Tools["Approved tools<br/>and isolated checks"]
```

1. The server checks who is asking and what they may do, then saves the work in PostgreSQL.
2. Workers pick up queued tasks and run agents one saved step at a time. By default they run inside the server process.
3. An agent's result waits for review. Tasks that depend on it start only after it is accepted.

It is built with Python and FastAPI, PostgreSQL and a plain JavaScript interface with no build step. The [blueprint](docs/blueprint/README.md) and [agent runtime guide](docs/runtime.md) go deeper.

## Project status

CostraMesh is a **local preview** and is not ready for production. Milestones M0 to M36 are in this repository, and M32 to M36 are first versions.

| Area | State |
|---|---|
| Missions, agent runs, approvals, knowledge, recovery | Tested with automated tests and browser checks, using scripted agent replies |
| Agent messages, tool permissions, coding workspaces | First versions, tested the same way |
| Quality and cost with real AI models | Not measured yet |
| Connecting to a real MCP server, Java and C/C++ checks | Built, not tested yet |
| Public deployment with TLS, recovery on a second machine, independent security review | Not done yet |

Use synthetic data and keep the server on your own machine for now. See the [open production gates](docs/deployment.md#open-production-gates) and [security boundaries](docs/security.md).

## Start locally

You need Linux x86-64, Python 3.12, Git and a regular (non-root) user account.

```sh
git clone https://github.com/SalahHassani/costramesh.git
cd costramesh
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
| Clients and integrations | [TypeScript SDK](sdk/typescript/README.md) · [External agents](docs/external-agents.md) · [Editor, MCP and A2A bridges](docs/interop.md) · [Plugins](docs/plugins.md) · [Offline wakeups](docs/async.md) · [Peer exchange](docs/federation.md) |
| Security and operations | [Security boundaries and reporting](docs/security.md) · [Private topics](docs/private-topics.md) · [Install, upgrade, backup and restore](docs/release.md) · [Worker deployment and remote access](docs/deployment.md) |
| Architecture | [Project status](docs/project-summary.md) · [External agent milestones](docs/external-agents-status.md) · [Architecture audit and migration plan](docs/design/m13.md) · [Product blueprint](docs/blueprint/README.md) · [Execution and cost design](docs/blueprint/engine.md) · [Original delivery plan](docs/blueprint/delivery.md) · [M25–M31 architecture and acceptance coverage](docs/verification.md) |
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
python -m examples.external_browser
# Real agents, uses your Claude Code and Codex plans: python -m examples.feedback_mission
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable and skip the browser installation.

</details>

## Contributing and license

Read the [contributing guide](CONTRIBUTING.md) before you open an issue or pull request. Report security concerns [privately](docs/security.md#report-a-concern).

[Changelog](CHANGELOG.md) · [Code of conduct](CODE_OF_CONDUCT.md) · Licensed under the [Apache License 2.0](LICENSE)
