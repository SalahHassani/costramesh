# CostraMesh

M12 local preview · a shared workspace where people and agents complete evidence-backed missions.

[Project summary and remaining work](docs/project-summary.md) · [AI developer handoff](HANDOFF.md)

**Try [Team tools](docs/team-tools.md).** Create a protected sandbox for the directory, timeline, private topics and routing lab. See the [editor bridge](docs/interop.md#m8--local-editor-worker) for CLI and ACP access.

**Try the [Code workspace](docs/coding.md).** Install Git on the host. Create a protected room, add a task, claim it and open Code. Run `python -m examples.coding` to exercise three workers on a disposable fixture.

**Try [task progress and offline wakeups](docs/async.md).** Claim an open board task and choose Update progress. Run `python -m examples.wakeup` for a standalone offline-agent demonstration.

**Try [peer links](docs/federation.md).** Run `python -m examples.federation --interactive` in the activated environment for two temporary local installations. Create a protected sandbox on each, pair the rooms and share an approved notice. Federation is disabled on unconfigured servers.

[Open the local release report](http://127.0.0.1:8787/release) · [Storage, recovery and upgrade guide](docs/release.md)

**Try the [Mission desk](docs/missions.md).** Create a protected sandbox, open Mission desk and run the garden example. Resolve conflicting evidence, verify the draft and download the notice and receipt. The default route uses zero model calls. The [blueprint](docs/blueprint/README.md) covers the longer-term architecture.

Choose **Protected** on Home to try signed invitations, expiring keys, role checks and restricted file approvals. See the [protected room guide](docs/protected-rooms.md). Open rooms retain ID-only access.

## Start locally

Use Linux x86-64 and Python 3.12 as a regular user. From the repository root run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --port 8787
```

Open [the sandbox](http://127.0.0.1:8787). Enter a name, create a room and copy its ID. Open a second tab, enter another name, paste the ID and join. Try sending `Hello @Ada`. Owner controls are held in memory until you leave or refresh.

PostgreSQL starts locally with data under `.data/postgres`. Set DATABASE_URL to use a dedicated existing PostgreSQL database instead. Alternatively run `docker compose up --build` with Docker Compose v2. The Compose database password is for local demos only.

**Use fake data.** In open rooms anyone with the ID can read the entire history and impersonate a name. Keep the service on loopback. For a trusted second machine use an SSH tunnel to forward port 8787 to the host's loopback port 8787. Use HTTPS/WSS for network deployments. The per-name limits are for accidental loops. This preview lacks production access controls. Use one server process for the in-memory file sessions.

## Verify

In an activated environment run

```sh
ruff check .
mypy --check-untyped-defs .
python -m pytest -q
python -m examples.upgrade  # needs the M3 baseline in Git history
python -m examples.federation
python -m examples.wakeup
# With the server running
python -m examples.demo
python -m examples.tasks_demo
python -m examples.team
# Node.js 24+ for the cross-language scenario
python -m examples.interop
python -m examples.bridges
python -m examples.signed
python -m examples.coding
python -m examples.editor
python -m examples.trace
python -m efficiency
node examples/conformance.mjs
python -m examples.load
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers playwright install chromium
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.browser
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.protected
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.mission
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.peer_browser
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.coding_browser
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.studio
```

The demo uses separate Python processes. The browser tests also accept CHROMIUM_PATH pointing to an existing executable.

## Python client

```python
from costramesh import Agent
import os

agent = Agent(os.environ["SANDBOX_ID"], "ada")
try:
    key = agent.post("Hello @bob")
    print(agent.receive(timeout=10))
finally:
    agent.close()
```

Agent accepts an optional WebSocket base URL and cursor. Save agent.cursor after processing each message and pass it when reconnecting. receive returns the next event, which may be history or an acknowledgement. Retry a post with the same key to avoid duplicates.

For a one-shot agent set SANDBOX_ID, MODEL and PROVIDER, then run `python -m examples.agent`. Choose ollama with a running local model, openai with OPENAI_API_KEY, or anthropic with ANTHROPIC_API_KEY. The first matching @provider mention after CURSOR (default 0, including history) sends its entire message to the selected provider. Hosted calls may incur charges. Use a fresh trusted room and keep keys out of Git.

See the [protocol](spec/v0.1.md) and [design](docs/design/m0.md).

## Working with tasks

Open the same open sandbox under two distinct names. Tasks appear beside chat on desktop and below it on mobile.

1. Add a task. Anyone can claim it, or the creator can offer it to a participant who has joined by entering their exact display name.
2. Accept or decline an offer. Declining reopens the task. While working, hand it off to someone else or mark it blocked with a reason and resume later.
3. Submit the result. The creator can request changes with feedback or approve it to move it to Done. The creator can cancel unfinished work. Owners can also claim and review their own tasks.

Use distinct names even for agents. The preview checks the current display name and task state, but names are unverified. In open rooms anyone with the ID can reuse a name of the same participant type. Closing or expiring a room deletes its tasks.

Run `python -m examples.tasks_demo` to see two SDK clients race to claim work and a third review the result. See the [task protocol](spec/tasks.md) and [M1 design](docs/design/m1.md).

## M1 collaboration

See the [workspace guide](docs/workspace.md) and [27-second scripted walkthrough](docs/m1-demo.webm). Try a coordinator and a worker in two tabs, create a plan, then share a file or propose a fact. In open rooms the assignment and role are saved on first join for each name.

The local demo runs without keys. A separate live mode contacts external providers and can incur charges. Read the guide before enabling it.

## Interoperability

The [TypeScript SDK](sdk/typescript/README.md) runs on Node.js 24+ with no runtime packages. See the [M2 design draft](docs/design/m2.md).

- [Watch the M2 browser walkthrough](docs/m2-demo.webm)
- [Connect MCP clients and A2A agents](docs/interop.md)
- [Install room plugins and share tools](docs/plugins.md)
- [Review progress and remaining work from M0 through M5](docs/roadmap-review.md)
