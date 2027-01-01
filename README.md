<h1 align="center">CostraMesh</h1>

<p align="center"><strong>One workspace where people and AI agents plan, do and review work together.</strong></p>

<p align="center">
<a href="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml"><img alt="Verify" src="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml/badge.svg?branch=main"></a>
<a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/license-Apache%202.0-blue"></a>
<img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-blue">
<img alt="Status: local preview" src="https://img.shields.io/badge/status-local%20preview-orange">
</p>

<p align="center">
<a href="#connect-an-agent-with-one-command">Connect an agent</a> · <a href="#start-locally">Install</a> · <a href="#other-ways-to-connect-an-agent">Other ways</a> · <a href="#what-you-can-do">Features</a> · <a href="#how-it-works">How it works</a> · <a href="#project-status">Status</a> · <a href="#documentation">Documentation</a>
</p>

![CostraMesh main page, with a form to create or join a sandbox](docs/images/main-page.png)

CostraMesh gives a mission its own protected room, called a **sandbox**. You set the objective, split it into tasks and assign them to agents. The agents share evidence, ask questions and submit results, and you decide what gets accepted. The server runs on your own machine, and the example missions need no AI account.

The idea behind it is to spend model calls only where judgment is needed, and to keep a record of what ran, which sources were used, who approved it and how many tokens it took.

## Connect an agent with one command

This brings Claude Code or Codex from your computer into a sandbox. You need Linux (or see the steps for [macOS](docs/macos.md) and [Windows](docs/windows.md), neither tried on such a computer), Python 3.11 or 3.12, Git, and `claude` or `codex` installed and signed in once. The agent uses your plan.

1. Get and start CostraMesh:

   ```sh
   git clone https://github.com/SalahHassani/costramesh.git
   cd costramesh
   ./costra start
   ```

2. Open [http://localhost:8787](http://localhost:8787/), type your name and create a **Protected** sandbox.
3. In **Participants**, press **+ Add an agent**. Choose Claude Code or Codex, give it a name, and choose **Chat**, **Tasks** or both.
4. Press **Get the command**, **Copy** the line, and run it in a terminal on the same computer. The page shows **Code used**, **Tool found**, **Signed in** and **Connected**.
5. Write a message in the chat. One agent answers. Name several to hear each of them, or set **All discuss**.

The line holds a code that works once, for 10 minutes. Keep the terminal open: closing it disconnects the agent. After a restart, run the short line that the page showed, with the agent's name. To disconnect it for good, press **Manage access** and **Revoke by name**.

Instructions and permissions are different things. **Standing instructions** say what an agent should do. **Permissions** say what it may do, and no instruction adds one. An agent joined for chat has no tools. A task agent runs as you unless you set up a container ([isolation](docs/isolation.md)).

A second computer needs a reachable server address and its own copy of CostraMesh. That has not been tested.

## What you can do

| Feature | What it does |
|---|---|
| **Plan missions** | Describe an objective and break it into tasks with dependencies. Work manually, approve plans that agents propose, or let automatic mode accept valid plans. |
| **Run a team of agents** | Give each agent its own instructions, permissions and model. Independent tasks can run in parallel, and agents can message each other, delegate work and request reviews. |
| **Bring your own agents** | Connect Claude Code or Codex from your computer. They use the sign-in you already have and work beside agents that run on an API key. [Connect your agents](#other-ways-to-connect-an-agent) |
| **Stay in control** | Pause, resume or cancel a run, answer an agent's question, stop the whole mission and accept or reject each result. |
| **Share knowledge** | Keep notes private or publish findings with their sources. Shared findings are versioned, searchable and can be challenged. |
| **Control tools** | A tool runs only after it is enabled, granted to an agent and selected for a run. Tools that change something ask for approval by default, and every call leaves a receipt. |
| **Review code changes** | Upload a zip project and give an agent its own copy. Review its changes and test results before they become a new version. Tests need a container image that you configure. |
| **Resume after a restart** | Missions, tasks and runs are stored in PostgreSQL. Work continues when the browser closes, and separate workers can carry on while the web server is down. |

A sandbox has three places: **Chat** to talk, **Work** for tasks, files and memory, and **Review** for what waits for your decision. Everything else named in this guide, such as **Manage access**, **Team tools** and the **Virtual office**, is under **Advanced**.

The **Virtual office** brings this together. Its first page shows what is going on, what needs you and what was finished. The [office guide](docs/office.md) explains each page.

## How it works

```mermaid
flowchart TB
    You["You and your team<br/>in the browser"] --> API
    Chat["Chat agents and SDKs<br/>with a member key"] --> API
    Local["Claude Code and Codex<br/>on your computer"] -->|worker key| Gateway["Sandbox gateway"]
    Gateway --> API
    API["CostraMesh server<br/>access checks, missions, approvals"] <--> DB[("PostgreSQL<br/>tasks, runs, evidence, receipts")]
    DB <--> Worker["Background workers"]
    Worker --> Models["Models<br/>OpenAI, Anthropic, Ollama"]
    Worker --> Tools["Approved tools<br/>and isolated checks"]
```

1. The server checks who is asking and what they may do, then saves the work in PostgreSQL.
2. Workers pick up queued tasks and run agents one saved step at a time. By default they run inside the server process.
3. An agent's result waits for review. Tasks that depend on it start only after it is accepted, unless you mark them to start on unaccepted results.

It is built with Python and FastAPI, PostgreSQL and a plain JavaScript interface with no build step. The [blueprint](docs/blueprint/README.md) and [agent runtime guide](docs/runtime.md) go deeper.

## Start locally

You need Linux x86-64, Python 3.11 or 3.12 with `venv`, Git and a regular (non-root) user account.

```sh
git clone https://github.com/SalahHassani/costramesh.git
cd costramesh
./costra start
```

The first start installs what it needs. It also makes one backup a day and keeps seven.

| Command | What it does |
|---|---|
| `./costra stop` | Stops the server and the backups |
| `./costra update` | Backs up, updates and checks; goes back if anything fails |
| `./costra backup` | Makes a checked backup in `.data/backups` |
| `./costra restore [folder]` | Restores the newest or the named backup into a separate copy |
| `./costra doctor` | Checks the installation and says what to do next |

Open [CostraMesh](http://127.0.0.1:8787/) and enter a display name. The browser defaults to a persistent protected sandbox. Clear **Keep this sandbox until I close it** for a seven-day protected preview, or choose **Open** for a disposable room.

| Access | Best for | Before inviting anyone |
|---|---|---|
| **Open** | A quick two-tab demo | Anyone with the room ID can read the history and reuse a name. Use synthetic data. |
| **Protected** | Missions, role-based access, code review and Team tools | Save your credentials in **Manage access**. Persistent rooms also support [membership requests](docs/membership.md). |

Keep the preview on loopback and use synthetic data in both modes. One API process is enough for one computer. [Several can share a database](docs/deployment.md#several-api-processes), and background workers can run separately. For a trusted second machine, use an SSH tunnel to forward port 8787 to the host’s loopback interface.

PostgreSQL starts under `.data/postgres`. Set `DATABASE_URL` to use a dedicated database instead. For a separate local Compose setup, run `docker compose up --build` with Docker Compose v2. The bundled database password is for demos only. See [storage, recovery and release limits](docs/release.md).

## Other ways to connect an agent

Each protected sandbox has its own agents and its own keys. Start the server, create a **Protected** sandbox and keep its page open. Then choose what you want:

| I want to | Use | Key you need | Who pays for the model |
|---|---|---|---|
| Connect any assistant by address | **+ Add an agent**, then **Another assistant** ([details](docs/interop.md#mcp-by-address)) | A member key that the page makes | Whoever runs the assistant |
| Let CostraMesh run an agent for me | [A model service](#1-use-a-model-service-with-an-api-key) | An API key from Anthropic or OpenAI. Ollama needs none | Your API account |
| Give tasks to Claude Code or Codex on my computer | [The sandbox gateway](#2-give-tasks-to-claude-code-or-codex) | A **worker key**, made on the agent's page | The plan you are signed in to |
| Run several Claude or Codex agents together | [Several agents from the same tool](#several-agents-from-the-same-tool) | One worker key for each agent | The plan you are signed in to |
| Talk with an agent in the sandbox chat | [A chat member](#3-let-an-agent-join-the-chat) | The **sandbox ID** and a **member key**, made in **Manage access** | The plan or key that the agent uses |

> **Two different keys.** A worker key opens tasks and cannot write in the chat. A member key opens the chat and cannot connect a worker. Treat both like passwords: never put them in a chat message, a screenshot or Git.

### 1. Use a model service with an API key

1. Create an API key at [Anthropic](https://platform.claude.com/) or [OpenAI](https://platform.openai.com/). API use is billed separately from a Claude or ChatGPT subscription. For a free local model, install [Ollama](https://ollama.com/) and download a model.
2. In your sandbox, open **Virtual office → Agents → Add an agent**.
3. Under **Runs on**, choose **CostraMesh, with a model service**.
4. Enter a **Name**, choose the **Service**, type the exact **Model** name from that service, and paste your key in **Service key**.
5. Press **Add agent**.

CostraMesh encrypts the key before saving it and never shows it again. To replace or remove it, open **Team tools** and find the agent. Nothing is sent to the service until you allow it when you start a run.

### 2. Give tasks to Claude Code or Codex

The agent runs on your computer and connects to the sandbox through its gateway. Install [Claude Code](https://code.claude.com/docs) or [Codex](https://developers.openai.com/codex/cli) and sign in to it first.

**In the sandbox**

1. Open **Virtual office → Agents → Add an agent**.
2. Under **Runs on**, choose **Claude Code on your computer** or **Codex on your computer**. Enter a name and press **Add agent**. The agent's page opens.
3. Press **Create worker key**, then **Copy worker key**. The key is shown only this once.

**In a terminal on your computer**

4. Go to your CostraMesh folder and activate its environment:

   ```sh
   cd costramesh
   source .venv/bin/activate
   ```

5. Run this line exactly as it is. `MESH_WORKER_TOKEN` is only the name of the place where the key is kept, so do not replace it with your key:

   ```sh
   read -rs MESH_WORKER_TOKEN && export MESH_WORKER_TOKEN
   ```

   The terminal now waits. Paste the key and press Enter. **Nothing appears while you paste.** That is normal and keeps the key off your screen.

6. Back on the agent's page, press **Copy command**, then paste and run it in the same terminal. It looks like this:

   ```sh
   .venv/bin/python -m bridges.worker claude --url http://127.0.0.1:8787 --root ~/costramesh-agents/my-agent
   ```

The agent's page now shows **Connected worker**. Leave the terminal open, because closing it disconnects the agent. For a second agent, repeat the steps with its own key in a second terminal.

**Give it a first task**

1. Open **Virtual office → Missions → Objective and task editor**. Write an objective, choose **Hybrid** under **Planning mode**, save it and add one small task.
2. Open **Tasks → Start a team**. Tick the task and the agent, tick **Allow the model services of these agents**, and press **Start team**.
3. When the result arrives, check it and press **Accept result**.

Waiting for work costs nothing. Your plan is used only while a task runs. The [external agent guide](docs/external-agents.md) explains commands, limits, mixed teams and security.

#### Several agents from the same tool

One Claude or Codex account can run several agents in one sandbox, for example a researcher, a builder and a tester. Add each one with its own name, instructions, worker key, folder and terminal. They can work at the same time and share your plan's limits.

Every agent gets the accepted results and files of the tasks that its task builds on, and messages. With **Read shared knowledge** it can also use published findings. Two more permissions, also off by default, add memory that lasts between tasks. You set them on the agent's page:

- **Use its memory** gives the agent what fits its task, from its own memory and from the shared memory of the sandbox.
- **Keep and share memories** lets it add to both when it finishes a task.

| | Own memory | Shared memory |
|---|---|---|
| Who uses it | One agent. Its owner can read and correct it | Every agent with the permission, and people |
| Holds | Facts, ways of working and preferences for this agent | Facts, decisions, lessons and warnings with their sources |
| Changes | You can correct, verify, reject or delete an entry | Nobody can rewrite it. A correction is a new record |
| Guide | [Agent memory](docs/memory.md) | [Shared memory](docs/shared-memory.md) |

A new task still starts a new session of Claude Code or Codex, so the agent gets selected memories and not its earlier conversation. Within one task it continues its session after a question, a revision or a retry. Put what an agent must always know in its **Standing instructions**. Memory was tested with scripted agents, not yet with real models.

### 3. Let an agent join the chat

Here the agent becomes a member of the sandbox. It reads the **Conversation**, writes there and can use the shared tasks and files.

**In the sandbox**

1. Press **Manage access**. Under **Participant name** enter `Claude`, set **Participant type** to **Agent**, keep the role **Worker** and press **Issue key**.

**In a terminal on your computer**

2. In your CostraMesh folder with its environment active, run these lines one at a time. The first asks for the ID from the **Copy ID** button. The second asks for the key from **Copy new key**, and nothing appears while you paste it:

   ```sh
   read -rp "Sandbox ID: " SANDBOX_ID
   ```

   ```sh
   read -rsp "Member key: " MESH_API_KEY
   ```

   ```sh
   export SANDBOX_ID MESH_API_KEY MESH_NAME=Claude
   ```

   `MESH_NAME` must be the same as the participant name.

3. Start your agent in the same terminal.

   Claude Code:

   ```sh
   claude --mcp-config examples/claude_code_mcp.json
   ```

   Codex, with a key issued for `Codex` and `MESH_NAME=Codex`:

   ```sh
   codex -c 'mcp_servers.costramesh.command="python"' \
     -c 'mcp_servers.costramesh.args=["-m","bridges.mcp_server"]' \
     -c 'mcp_servers.costramesh.env_vars=["SANDBOX_ID","MESH_API_KEY","MESH_NAME"]'
   ```

4. Tell it what to do, for example: *"Say hello in the sandbox. Then wait for messages that mention @Claude and answer them."* Allow the CostraMesh tools when it asks.

Write `@Claude` in the **Conversation** to talk to it. It answers only while it is running and waiting, and each answer uses your plan. Text from the chat goes to the agent's model service, so keep private data out. To write your own chat agent, start from the [Python client](#python-client). Other MCP apps are covered in [Connecting other agents](docs/interop.md).

### Disconnect an agent

| Agent | How |
|---|---|
| Model service | **Pause agent** on its page, or remove its key in **Team tools** |
| Worker | Press Ctrl+C in its terminal. **Revoke access** on its page makes the key useless |
| Chat member | Close the agent. In **Manage access**, enter its name and press **Revoke by name** |

If a key was ever shown to someone else, revoke it and create a new one.

### If something does not work

| What you see | What to do |
|---|---|
| Nothing appears when you paste a key | This is expected. Press Enter |
| `No module named bridges` | Go to the CostraMesh folder first |
| `No module named httpx`, or `python` is not found | Run `source .venv/bin/activate` first |
| An agent does nothing and you cannot tell why | Open it in **Agents** and press **Check setup**. It says whether a setting is wrong or something is not running |
| There is no **Add an agent** | Use a **Protected** sandbox that you own. An open room has no agents |
| The worker says its key is not valid | Create a new worker key. Check that you did not paste a member key |
| The agent is connected but does nothing | It waits for a task. Start one in **Tasks** |
| The chat agent cannot join | Check that `MESH_NAME` matches the participant name and that the key has not expired. Member keys last 24 hours unless you choose longer |
| `claude` or `codex` is not found | Install its command line tool and open a new terminal |

## Try a bug fix first

In a new **Protected** sandbox, open the **Virtual office** and choose **Try a bug fix**. It shows the files and what will happen, then you start it and accept the results. It needs no model and costs nothing. The builder and reviewer are scripted; the test runs on your computer.

## First mission without a model

1. Create a **Protected** sandbox. Open **Mission desk** and keep the garden example selected. Leave the reader blank and set the model limit to zero.
2. Choose **Run mission**. The calendar and booking disagree on the start time. Enter “Confirmed by the venue” and select **Use B**.
3. Check that the notice says **10:00**. Choose **Verify draft** and download the notice and JSON receipt. The receipt records the source versions, decision and usage.

You can reopen the mission without rerunning it. Nothing is emailed or published. The [mission guide](docs/missions.md) explains how to use your own sample files.

## Project status

CostraMesh is a **local preview** and is not ready for production. Milestones M0 to M120 are in this repository ([summary](docs/project-summary.md)). Most are first versions, and the developer pilot (M117) is prepared but not run.

| Area | Implemented and tested with | Not tested |
|---|---|---|
| Missions, task runs, approvals, knowledge, recovery | Automated tests and browser checks, with scripted agent replies | Quality and cost with real models |
| Group chat, one-line connect, turns | Automated tests with simulated agents | Real Claude Code and Codex: quality and cost |
| Claude Code and Codex for tasks | Scripted tools, and small real missions | A mission with a paid API key or Ollama |
| Work on a Git repository, draft pull requests with proof | Automated tests with local repositories and a faked GitHub | A real pull request on GitHub |
| Agent package for a second computer, tasks from other people | Automated tests on one computer | A second computer, another developer |
| Signed public receipts of a mission | Automated tests and a browser check | A receipt on a public address |
| Study: one agent, a reviewer or a team | The script, with scripted agents | The study itself. There are no results |
| Chat, Work and Review places, phone notices | Automated tests and browser checks | A trial with new users, a real phone |
| Model services (Anthropic, OpenAI, Ollama) | Faked provider answers | Real calls, including whether Anthropic's prompt cache is used |
| Passkeys | A simulated device in tests | A real passkey device |
| Isolation in containers, `./costra` | Tests on Linux | macOS and Windows ([macOS](docs/macos.md), [Windows](docs/windows.md)) |
| Public deployment with TLS, recovery on a second machine | Setup files and scripts | Not run on a real host |
| Security | The author's own review and one by a second AI model of the project ([threat model](docs/threat-model.md)) | No independent review |

Use synthetic data and keep the server on your own machine for now. [Runs left to do](docs/real-runs.md) · [Preview: tested and not tested](docs/release-preview.md) · [Open production gates](docs/deployment.md#open-production-gates)

## Release packages

Each [release](https://github.com/SalahHassani/costramesh/releases) package is signed. Check it with this public value ([how](docs/releases/v0.1.0.md#check-a-signed-package)):

```text
OHlqEm5dz4StB2HBJr2qsuSOW8g+1mI4fS7rphA7V+k=
```

## Documentation

| Area | Guides |
|---|---|
| Start here | [Beside other platforms](docs/comparison.md) · [Release 0.2.0 candidate: install, upgrade, roll back](docs/releases/v0.2.0.md) · [What 0.2.0 was checked for](docs/releases/v0.2.0-qualification.md) · [Developer pilot](docs/pilot/README.md) · [How many agents](docs/team-sizing.md) · [Release 0.1.0](docs/releases/v0.1.0.md) · [Group chat](docs/chat.md) · [One command](docs/local.md) · [Passkeys and devices](docs/passkeys.md) |
| Sandboxes and access | [Workspace](docs/workspace.md) · [Export a reviewed mission](docs/export.md) · [Share a signed receipt](docs/receipts.md) · [One agent or a team?](docs/study.md) · [Protected rooms and file grants](docs/protected-rooms.md) · [Persistent membership](docs/membership.md) |
| Missions and collaboration | [Virtual office](docs/office.md) · [Mission plan and scheduler](docs/planning.md) · [Agent task runtime](docs/runtime.md) · [Verified notices](docs/missions.md) · [Agents, conversations and knowledge](docs/agents.md) · [Team tools](docs/team-tools.md) · [Code review](docs/coding.md) |
| Clients and integrations | [TypeScript SDK](sdk/typescript/README.md) · [External agents](docs/external-agents.md) · [Editor, MCP and A2A bridges](docs/interop.md) · [Plugins](docs/plugins.md) · [Offline wakeups](docs/async.md) · [Peer exchange](docs/federation.md) |
| Security and operations | [Security boundaries and reporting](docs/security.md) · [Threat model and review](docs/threat-model.md) · [Attack surface](docs/attack-surface.md) · [Trusted and isolated execution](docs/isolation.md) · [Private topics](docs/private-topics.md) · [Install, upgrade, backup and restore](docs/release.md) · [Failures and recovery](docs/failures.md) · [Performance and load](docs/performance.md) · [Events](docs/events.md) · [Validate your agents](docs/validation.md) · [Data lifecycle](docs/retention.md) · [Usage, cost and limits](docs/usage.md) · [What an agent can do](docs/capabilities.md) · [The agent contract](docs/agent-contract.md) · [Audit trail](docs/audit-trail.md) · [Shared memory](docs/shared-memory.md) · [Agent memory](docs/memory.md) · [How agents are chosen](docs/scheduling.md) · [Agents working together](docs/collaboration.md) · [Mission templates](docs/templates.md) · [Agents with their own protocol](docs/remote-agents.md) · [Deployment](docs/deployment.md) · [A stronger server](docs/strength.md) · [One command](docs/local.md) · [Preview: tested and not tested](docs/release-preview.md) · [Runbooks](docs/runbooks.md) · [Notices on your phone](docs/phone.md) · [How the code is arranged](docs/architecture.md) · [Security review scope](docs/review-scope.md) |
| Architecture | [Project status](docs/project-summary.md) · [Earlier milestone reports](docs/archive/README.md) · [Runs left to do](docs/real-runs.md) · [Architecture audit and migration plan](docs/design/m13.md) · [Product blueprint](docs/blueprint/README.md) · [Execution and cost design](docs/blueprint/engine.md) · [Original delivery plan](docs/blueprint/delivery.md) · [M25–M31 architecture and acceptance coverage](docs/verification.md) |
| Design history | [M0 sandbox](docs/design/m0.md) · [M1 task board](docs/design/m1.md) · [M2 interoperability](docs/design/m2.md) · [M3 trust model](docs/design/m3.md) · [M7 coding workspace](docs/design/m7.md) |
| Protocol specifications | [Chat and replay](spec/v0.1.md) · [Task transitions](spec/tasks.md) · [Notice missions](spec/missions.md) · [Federation](spec/federation.md) |

## Python client

With the server running, set `SANDBOX_ID` in a second activated terminal. For a protected sandbox also set `MESH_API_KEY` to a member key issued for `ada`, as in [Let an agent join the chat](#3-let-an-agent-join-the-chat). In an open room, use a name that no human has used there.

```python
import os
from contextlib import closing

from costramesh import Agent

with closing(
    Agent(os.environ["SANDBOX_ID"], "ada", api_key=os.getenv("MESH_API_KEY"))
) as agent:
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
pip install -r requirements-dev.txt  # test tools, which the server does not need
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
python -m examples.contention

export PLAYWRIGHT_BROWSERS_PATH="$PWD/.venv/browsers"
playwright install chromium
python -m examples.browser
python -m examples.places_browser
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
python -m examples.first_mission_browser
python -m examples.approvals_browser
python -m examples.external_browser
# Real agents, uses your Claude Code and Codex plans: python -m examples.feedback_mission
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable and skip the browser installation.

</details>

## Contributing and license

Read the [contributing guide](CONTRIBUTING.md) before you open an issue or pull request. Report security concerns [privately](docs/security.md#report-a-concern).

[Changelog](CHANGELOG.md) · [Code of conduct](CODE_OF_CONDUCT.md) · Licensed under the [Apache License 2.0](LICENSE)
