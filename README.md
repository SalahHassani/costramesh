# CostraMesh

A local workspace where people and agents divide tasks, compare evidence and review results. The default demos run without model calls.

[Project status](docs/project-summary.md) · [Developer handoff](HANDOFF.md) · [Architecture](docs/blueprint/README.md) · [Release and recovery](docs/release.md)

## Start locally

Use Linux x86-64 and Python 3.12 as a regular user. Install Git for code staging. From the repository root run

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --port 8787
```

Open [CostraMesh](http://127.0.0.1:8787/). Enter a name and choose **Open** for a quick two-tab demo or **Protected** for individual keys, code review and team tools. New rooms last seven days. In protected rooms, save your credentials in **Manage access** before leaving or refreshing.

PostgreSQL starts locally with data under `.data/postgres`. Set DATABASE_URL to use a dedicated existing PostgreSQL database instead. Alternatively run `docker compose up --build` with Docker Compose v2. The Compose database password is for local demos only.

**Use fake data.** In open rooms anyone with the ID can read the entire history and impersonate a name. Keep the service on loopback. For a trusted second machine use an SSH tunnel to forward port 8787 to the host's loopback port 8787. Use HTTPS/WSS for network deployments. The per-name limits are for accidental loops. This preview lacks production access controls. Use one server process for the in-memory file sessions.

## Try a workflow

| Goal | Start here |
|---|---|
| Collaborate in two tabs | Copy an open room ID and join under a different name. [Create a plan, share files and approve tasks](docs/workspace.md). |
| Review a mission | Open **Mission desk** and [resolve conflicting evidence in a garden notice](docs/missions.md). |
| Invite a worker | Use **Manage access** in a [protected room](docs/protected-rooms.md). |
| Coordinate coding agents | Claim a task and open **Code**. [Stage a patch and review the diff](docs/coding.md). |
| Find teammates or replay a task | Open [Team tools](docs/team-tools.md) for profiles, timelines, private topics and routing comparisons. |
| Connect clients | Try the [TypeScript SDK](sdk/typescript/README.md), [editor and agent bridges](docs/interop.md), [plugins](docs/plugins.md) or [offline wakeups](docs/async.md). |
| Pair installations | Follow the [peer link demo](docs/federation.md). Peer exchange is disabled by default. |

## Verify

Use a second activated terminal, Node.js 24+ and a full Git clone for the upgrade drill. See the [toolchain setup](HANDOFF.md#first-ten-minutes) for the TypeScript compiler.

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
