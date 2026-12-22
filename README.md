# CostraMesh

CostraMesh is a local workspace where people and software agents share tasks, compare evidence and review results. When two sources disagree, a person can resolve the conflict and see how that decision shaped the final output.

**Local preview · M0–M24** · [Project status](docs/project-summary.md) · [Architecture and migration plan](docs/design/m13.md) · [Developer handoff](HANDOFF.md) · [Next steps](#recommended-next-steps)

The default demos run without model calls or provider accounts. The mission engine currently prepares event notices. The general task board also supports plans, handoffs, file revisions and human approval.

## Start locally

Use Linux x86-64 and Python 3.12 as a regular user. Install Git for code staging. From the repository root run

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --port 8787
```

Open [CostraMesh](http://127.0.0.1:8787/) and enter a display name. Preview rooms last seven days by default. Choose **Keep this sandbox until I close it** in Protected mode for a persistent workspace.

| Access | Best for | Before inviting anyone |
|---|---|---|
| **Open** | A quick two-tab demo | Anyone with the room ID can read the history and reuse a name. Use synthetic data. |
| **Protected** | Missions, role-based access, code review and Team tools | Save your credentials in **Manage access**. Persistent rooms also support [membership requests](docs/membership.md). |

Keep the preview on loopback and use synthetic data in both modes. Run one server process because active sessions are held in memory. For a trusted second machine, use an SSH tunnel to forward port 8787 to the host’s loopback interface.

PostgreSQL starts under `.data/postgres`. Set `DATABASE_URL` to use a dedicated database instead. For a separate local Compose setup, run `docker compose up --build` with Docker Compose v2. The bundled database password is for demos only. See [storage, recovery and release limits](docs/release.md).

## First mission without a model

1. Create a **Protected** sandbox. Open **Mission desk** and keep the garden example selected. Leave the reader blank and set the model limit to zero.
2. Choose **Run mission**. The calendar and booking disagree on the start time. Enter “Confirmed by the venue” and select **Use B**.
3. Check that the notice says **10:00**. Choose **Verify draft** and download the notice and JSON receipt. The receipt records the source versions, decision and usage.

You can reopen the mission without rerunning it. Nothing is emailed or published. The [mission guide](docs/missions.md) explains how to use your own sample files.

## Try a workflow

| Goal | Start here |
|---|---|
| Collaborate in two tabs | Copy an open room ID and join under a different name. [Create a plan, share files and approve tasks](docs/workspace.md). |
| Invite a worker | Use **Manage access** in a [protected room](docs/protected-rooms.md). |
| Plan a shared mission | Use the [mission workspace](docs/planning.md) to set an objective, schedule dependent tasks, and review activity. |
| Configure an agent or request a model reply | Open [Agents and conversations](docs/agents.md) in Team tools. |
| Coordinate coding agents | Claim a task and open **Code**. [Stage a patch and review the diff](docs/coding.md). |
| Find teammates or replay a task | Open [Team tools](docs/team-tools.md) for profiles, timelines, private topics and routing comparisons. |
| Connect clients | Try the [TypeScript SDK](sdk/typescript/README.md), [editor and agent bridges](docs/interop.md), [plugins](docs/plugins.md) or [offline wakeups](docs/async.md). |
| Pair installations | Follow the [peer link demo](docs/federation.md). Peer exchange is disabled by default. |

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
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable and skip the browser installation.

</details>

## Recommended next steps

These are proposals, in priority order.

1. **Verify installation and recovery.** Start Compose on a clean host, restore a synthetic backup on a second machine and confirm that completed tasks survive. An older backup can restore revoked credentials. Reconcile revocations and rotate affected keys before reconnecting clients.
2. **Test a second mission.** Turn issue reports and reviewed patches into a release note. Require a source for every claim, flag contradictory reports and rerun only the affected checks when evidence changes.
3. **Measure real routing costs.** Compare direct, single-agent and team runs on the same cases. Track accepted results, retries, latency and cost per accepted result. The [routing lab](docs/team-tools.md#routing-experiment) uses simulated units. Run provider trials only with an approved budget.
4. **Validate external integrations.** Exercise cancellation in two independent editors and test the [draft PR workflow](docs/coding.md) on a disposable repository with explicit approval. Keep arbitrary repository execution disabled until isolation is independently reviewed.
5. **Review privacy before wider deployment.** Obtain an independent review of [private topics](docs/private-topics.md), key replacement, retention and membership changes before using sensitive data.

[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Apache License 2.0](LICENSE)
