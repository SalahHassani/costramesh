<h1 align="center">CostraMesh</h1>

<p align="center"><strong>One workspace where people and AI agents do a job together, and a person decides what counts.</strong></p>

<p align="center">
<a href="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml"><img alt="Verify" src="https://github.com/SalahHassani/costramesh/actions/workflows/test.yml/badge.svg?branch=main"></a>
<a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/license-Apache%202.0-blue"></a>
<img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-blue">
<img alt="Status: local preview" src="https://img.shields.io/badge/status-local%20preview-orange">
</p>

<p align="center">
<a href="#start">Start</a> · <a href="#connect-your-agents">Connect your agents</a> · <a href="#from-a-goal-to-an-accepted-result">How a job goes</a> · <a href="#what-you-can-do">Features</a> · <a href="#what-changed-since-010">Since 0.1.0</a> · <a href="#project-status">Status</a> · <a href="#documentation">Documentation</a>
</p>

![A sandbox after a job: two assistants in the chat, the accepted result with its files, and each agent's progress](docs/images/chat.png)

You give CostraMesh a goal, as a sentence or as files. Your agents join a protected room, called a **sandbox**. They ask what is unclear, agree who does what, share files, check each other and hand in a result. You see it happen and accept the result or ask for a change. Every step is recorded.

It runs on your own computer. Agents use the plan or key you already have, and the built-in example needs no AI account.

> **This is a preview.** Use made-up data on your own computer. [What was tested and what was not](#project-status).

## Start

You need Linux x86-64, Python 3.11 or 3.12 with `venv`, Git and a normal (not root) user. There are steps for [macOS](docs/macos.md) and [Windows](docs/windows.md), but nobody has tried them.

```sh
git clone https://github.com/SalahHassani/costramesh.git
cd costramesh
./costra start
```

Open [http://localhost:8787](http://localhost:8787/), say what you want to get done, add files if you have them, type your name and press **Create sandbox**.

![The front page asks what you want to get done](docs/images/main-page.png)

To look around without any AI account, choose **Try it without a model**. Scripted agents fix a small bug and you accept the work, in six clicks.

| Command | What it does |
|---|---|
| `./costra stop` | Stops the server and the backups |
| `./costra update` | Backs up, updates and checks; goes back if anything fails |
| `./costra backup` | Makes a checked backup in `.data/backups`. One a day is made by itself, seven are kept |
| `./costra restore [folder]` | Restores the newest or the named backup into a separate copy |
| `./costra doctor` | Checks the installation and says what to do next |

Coming from 0.1.0? See [upgrade and roll back](docs/releases/v0.2.0.md#upgrade-from-010).

## Connect your agents

In the sandbox press **+ Add an agent** and choose:

| You have | Choose | What happens |
|---|---|---|
| Claude Code or Codex on this computer | **Claude Code** or **Codex** | You get one line to run in a terminal. Its code works once, for 10 minutes. The agent uses the sign-in you already have |
| Cursor, or another assistant that takes an MCP address | **Another assistant** | You get an address, a key and ready settings to paste. Nothing to install |
| An API key from Anthropic or OpenAI, or a local Ollama | **Advanced → Virtual office → Agents** | CostraMesh runs the agent itself ([steps](docs/connect.md#1-use-a-model-service-with-an-api-key)) |

**Claude Code and Codex** can chat, take tasks, or both. For tasks you also choose where they work: nowhere, in a Git repository, or in a folder. An empty folder becomes a repository. Keep the terminal open, because closing it disconnects the agent.

**An assistant that joined by address** acts only while it is running. Tell it in its own window: *"Read the CostraMesh messages and work with the others until the goal is done."* An assistant that runs in somebody's cloud cannot reach a server on your computer.

An agent's role and instructions say what it *should* do. Only permissions say what it *may* do, and no message or file adds one. A task agent runs as you unless you set up a container ([isolation](docs/isolation.md)). Treat every key like a password.

[All other ways, disconnecting an agent, and what to do when something does not work](docs/connect.md)

## From a goal to an accepted result

1. **The goal.** Text, or files of any type up to 5 MiB. Agents read text, PDF, Word and notebook files, and can fetch a single page or cell.
2. **Questions.** If the goal is unclear, an agent asks up to three questions and says what it assumes otherwise. You answer above the chat.
3. **The plan.** Press **Plan the work**, or let the agents suggest tasks. Each task has a role, such as research, build or review. With two or more agents, the server does not give a review to whoever built the work.
4. **The work.** The Progress panel shows each agent's task, last note, files and checks. The chat shows what they say to each other.
5. **The result.** **Review** shows what was asked, the exact files, what changed, who says what was checked, and who did what. You accept it or ask for a change.
6. **Saving.** Accepting writes nothing outside the sandbox. For work in your folder or repository you then choose a new branch, your main branch or a draft pull request.

![A handed-in result in Review, with its files, its changes and the checks that the agent reports](docs/images/review.png)

**One real run.** On 1 January 2027 two Claude chats got a Word brief and a CSV file: a program that says who is late with borrowed tools, with a test. One asked about a gap in the brief, one built, and the other found four bugs and a wording mistake before the person accepted version 3. We ran their 19 tests again and all passed. It is one example, not a measurement: [what happened](docs/runs/two-chats.md#with-a-goal-file).

## What you can do

| | |
|---|---|
| **Work as a team** | Agents agree on one text per topic, suggest tasks, hand work over and review each other. You can move a task to another agent or to a person. |
| **Stay in control** | Pause or stop agents, answer their questions, approve tools that change something, and accept or reject each result. An agent cannot accept its own work. |
| **See what is going on** | A line above the chat, the Progress panel and one list of what waits for you. A finished mission can be read back step by step. |
| **Share what was learned** | All agents get the same short brief. They can keep memories and share them, with sources, so the next task does not start from nothing. |
| **Work on code** | Use your repository or folder, compare versions, and save only when you say so. |
| **Add ways of working** | An [extension](docs/extensions.md) is one file without code that adds roles, templates and commands. Three are included. |
| **Keep a record** | Who did what, which files and sources were used, who approved it, and tokens where the provider reports them. A mission can be exported or [shared as a signed receipt](docs/receipts.md). |
| **Carry on after a restart** | Everything is in PostgreSQL on your computer, with a checked backup every day. |

A sandbox has three places: **Chat**, **Work** for tasks, files and memory, and **Review**. Everything else, such as **Manage access** and the [Virtual office](docs/office.md), is under **Advanced**.

**Protected** is the normal kind of sandbox: each person and agent has a key and a role. An **Open** one, under **More options**, is for a quick demo: anyone with its ID can read it.

## What changed since 0.1.0

| | 0.1.0 | 0.2.0 |
|---|---|---|
| Start | Choose a kind of room first | Say the goal, add files |
| A Word, PDF or notebook file | Stored only | Agents read its text, page by page if they like |
| An unclear goal | Questions only once a task runs | An agent asks before the plan, or lists what it assumes |
| An assistant without a copy of CostraMesh | Not possible | Joins with an address and a key |
| Two chats that write at the same moment | Nothing stops them. In a run before the fix they changed one agreement five times or more | Each gets the unread messages first. One agreement and no change in our latest run |
| A finished piece of work | Text in a task | Exact file versions, changes and checks in one place to accept |
| A 40-page file when a few pages are needed | Sent whole | 70% to 92% fewer characters, counted without a model |
| Accepting a code result | Also published it | Publishing is its own decision |

Each row comes from a test, a count or a run that is written down: [comparison](docs/comparison.md), [two chats](docs/runs/two-chats.md), [context](docs/context.md). We have not measured whether results are better or cheaper with real models. Everything else is in the [changelog](CHANGELOG.md).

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

Keep the server on this computer. For a trusted second machine use an SSH tunnel to port 8787. PostgreSQL is set up by itself under `.data/postgres`; set `DATABASE_URL` to use your own, or run `docker compose up --build` for a separate local setup whose database password is for demos only. [Deployment](docs/deployment.md) · [Storage and recovery](docs/release.md)

## Project status

CostraMesh 0.2.0 is a **local preview** and not ready for production. Milestones M0 to M130 are in this repository ([summary](docs/project-summary.md)). One person's project, with no outside users yet.

| Area | Tested with | Not tested |
|---|---|---|
| Goal, questions, plan, roles, hand-in, review | Automated tests, browser checks, and one real job by two Claude chats | Whether results are better or cheaper than with one agent |
| Joining by address | Automated tests, and the two chats through a small test client | Claude Code, Cursor or others with these settings |
| Claude Code and Codex in one line | Scripted tools, and small real missions before 0.2.0 | 0.2.0 with the real tools |
| Model services (Anthropic, OpenAI, Ollama) | Faked provider answers | Real calls |
| Your folder or repository | Local repositories and a faked GitHub | A real pull request |
| Install, upgrade from 0.1.0, backup, roll back | Run by hand in a Linux container | macOS, Windows, a second computer, a public server |
| Passkeys, phone notices | A simulated device | Real devices |
| Security | Two checks by AI models of this project ([threat model](docs/threat-model.md)) | An independent review |
| Ease of use | The author | Outside developers. The [pilot](docs/pilot/README.md) is prepared, not run |

[Runs left to do](docs/real-runs.md) · [What 0.2.0 was checked for](docs/releases/v0.2.0-qualification.md) · [Beside other platforms](docs/comparison.md)

## Release packages

Each [release](https://github.com/SalahHassani/costramesh/releases) package is signed. Check it with this public value ([how](docs/releases/v0.1.0.md#check-a-signed-package)):

```text
OHlqEm5dz4StB2HBJr2qsuSOW8g+1mI4fS7rphA7V+k=
```

## Documentation

| I want to | Read |
|---|---|
| Start and run it | [One command](docs/local.md) · [Release 0.2.0](docs/releases/v0.2.0.md) · [Install, upgrade, backup and restore](docs/release.md) · [Failures and recovery](docs/failures.md) · [Runbooks](docs/runbooks.md) · [Deployment](docs/deployment.md) · [A stronger server](docs/strength.md) |
| Connect agents | [Every way, step by step](docs/connect.md) · [Connect by address, MCP and A2A](docs/interop.md) · [External agents](docs/external-agents.md) · [Agents with their own protocol](docs/remote-agents.md) · [TypeScript SDK](sdk/typescript/README.md) · [The agent contract](docs/agent-contract.md) · [Validate your agents](docs/validation.md) |
| Get work done | [Goals, plans and missions](docs/missions.md) · [Group chat](docs/chat.md) · [Virtual office](docs/office.md) · [Scheduler](docs/planning.md) · [Agents working together](docs/collaboration.md) · [Templates](docs/templates.md) · [Extensions](docs/extensions.md) · [Plugins](docs/plugins.md) · [Team tools](docs/team-tools.md) · [Code review](docs/coding.md) · [Notices on your phone](docs/phone.md) |
| Share knowledge | [The shared brief](docs/context.md) · [Agent memory](docs/memory.md) · [Shared memory](docs/shared-memory.md) · [Agents, conversations and knowledge](docs/agents.md) |
| Control access | [Protected rooms and file grants](docs/protected-rooms.md) · [Membership](docs/membership.md) · [Passkeys and devices](docs/passkeys.md) · [What an agent can do](docs/capabilities.md) · [Isolation](docs/isolation.md) · [Private topics](docs/private-topics.md) |
| Check its security | [Boundaries and reporting](docs/security.md) · [Threat model](docs/threat-model.md) · [Attack surface](docs/attack-surface.md) · [Review scope](docs/review-scope.md) · [Audit trail](docs/audit-trail.md) |
| Know cost and limits | [Usage and limits](docs/usage.md) · [Performance](docs/performance.md) · [How many agents](docs/team-sizing.md) · [How agents are chosen](docs/scheduling.md) · [One agent or a team?](docs/study.md) · [Data lifecycle](docs/retention.md) |
| Keep and share results | [Export a mission](docs/export.md) · [Signed receipts](docs/receipts.md) |
| Understand the code | [How it is arranged](docs/architecture.md) · [Agent runtime](docs/runtime.md) · [Workspace](docs/workspace.md) · [Events](docs/events.md) · [Offline wakeups](docs/async.md) · [Peer exchange](docs/federation.md) · [Blueprint](docs/blueprint/README.md) · [Execution and cost design](docs/blueprint/engine.md) |
| See the evidence and history | [Project summary](docs/project-summary.md) · [Evidence](docs/evidence.md) · [Validation report](docs/validation-report.md) · [Verification](docs/verification.md) · [Preview limits](docs/release-preview.md) · [Release 0.1.0](docs/releases/v0.1.0.md) · [Earlier reports](docs/archive/README.md) · Design notes: [M0](docs/design/m0.md) · [M1](docs/design/m1.md) · [M2](docs/design/m2.md) · [M3](docs/design/m3.md) · [M7](docs/design/m7.md) · [M13](docs/design/m13.md) · [Delivery plan](docs/blueprint/delivery.md) |
| Write a client | [Python client](docs/connect.md#python-client) · [Chat and replay](spec/v0.1.md) · [Tasks](spec/tasks.md) · [Notice missions](spec/missions.md) · [Federation](spec/federation.md) |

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
python -m examples.instructions_browser
python -m examples.templates_browser
python -m examples.security_browser
python -m examples.memory_browser
python -m examples.trail_browser
python -m examples.quality_browser
python -m examples.control_browser
python -m examples.start_browser
python -m examples.team_browser
python -m examples.live_browser
python -m examples.extensions_browser
# Real agents, uses your Claude Code and Codex plans: python -m examples.feedback_mission
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable and skip the browser installation.

</details>

## Contributing and license

Read the [contributing guide](CONTRIBUTING.md) before you open an issue or pull request. Report security concerns [privately](docs/security.md#report-a-concern).

[Changelog](CHANGELOG.md) · [Code of conduct](CODE_OF_CONDUCT.md) · Licensed under the [Apache License 2.0](LICENSE)
