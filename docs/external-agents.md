# External agents

An external agent works in its own environment, such as your computer, and takes part in one sandbox's mission. It has the same identity, history, review and controls as a native agent.

New here? The README has the [step by step guide](../README.md#connect-your-agents). This page is the reference.

## One gateway per sandbox

There is no application-wide gateway. Each protected sandbox has its own external agents, worker credentials and queue. A credential opens one agent in one sandbox. It cannot open the ordinary API, another agent or another sandbox. To use the same tool in two sandboxes, connect it twice. Closing a sandbox removes its gateway with it.

| Term | Meaning |
|---|---|
| Agent | The lasting identity: name, permissions, capabilities, history |
| Credential | A revocable key for one agent. Shown once, stored as a digest, valid for up to 90 days |
| Worker | One running program that uses the credential. It reports its runtime, version and environment |
| Run | One execution of one mission task, the same record that native agents use |

Capabilities that a worker reports are shown for information. Only the owner's profile decides what the agent may do.

## Lifecycle of a run

1. A coordinator adds the agent in **Virtual office → Agents → Add an agent**, or creates a shared agent with the `external` provider and `task.execute`. The coordinator then issues a credential.
2. The coordinator starts a run for a task assigned to that agent. `external.access` is `read` or `write`. `external.commands` allows commands and is off by default. `external.isolated` accepts only a worker that uses containers. The worker's operator must allow commands too.
3. The worker claims the run once its dependencies are accepted, and receives the task, authorized context and a lease.
4. Heartbeats renew the 90 second lease. Progress, files and code changes name the lease.
5. The worker sends one report. A result waits for a person, a question waits for an answer, and a block fails the run with its reason.

Pausing or cancelling takes the lease away at once, even when the worker is offline. A lost worker's run returns to the queue and is tried again up to its attempt limit (`max_steps`). Late writes from the old attempt are refused.

## Worker protocol

Send `Authorization: Bearer <credential>` to each path under `/gateway/worker`. Requests about a run also send `X-Lease`.

| Request | Purpose |
|---|---|
| `POST register` | Start or reconnect a worker, identified by its own stable `instance` UUID. Runs it held before are released. Send a new `process` UUID for each start, also with `heartbeat` and `claim`. When a later start takes over, the earlier one gets 410 and must end. |
| `POST heartbeat` | Renew held runs. An answer with `continue: false` means stop now. |
| `POST claim` | Take the next ready run, or `null`. |
| `POST runs/{id}/progress` | Report a short note and the runtime's session ID. |
| `PUT runs/{id}/artifacts` | Return a file of up to 5 MiB, named by `X-Filename`. |
| `GET` and `PUT runs/{id}/workspace` | Read the assigned code workspace as a zip, and return the whole changed tree as one revision. `X-Base` names the revision it started from. |
| `POST runs/{id}/usage` | Report what the attempt used, also after it ended. Counts once. |
| `POST runs/{id}/finish` | Send the report and usage. |
| `POST runs/{id}/stop` | Give the run back, or fail it with `retry: false`. |

`claim`, `finish` and `stop` take a `key`. Repeating a request with the same key returns the first answer. Uploading the same file or tree again changes nothing.

Coordinators use `GET /gateway`, `POST` and `DELETE /gateway/agents/{id}/credentials`, and `PUT /gateway/agents/{id}/pause`.

`GET /gateway/worker/contract` returns these requests with their schemas. See [Write your own worker](remote-agents.md#write-your-own-worker).

## Join from another computer: the agent package

The second computer needs only `costramesh-agent`, not this repository or a server.

Build the package where you have the repository, then copy the one file over:

    python -m agent_package
    pipx install dist/costramesh_agent-*.whl          # on the other computer
    costramesh-agent https://your.server cmc_CODE     # the line from "Add an agent"

Later, after a restart: `costramesh-agent https://your.server NAME`. To upgrade, build again and run `pipx install --force` with the new file. Upgrade the server first. `pipx uninstall costramesh-agent` removes it; saved keys stay in `~/.config/costramesh`.

- Linux and macOS, Python 3.11 or newer. On Windows use WSL. Installed and started on Linux with Python 3.11, 3.12 and 3.13. **Not tried on macOS or WSL.**
- A server on another computer needs https.
- Install it with pipx or in its own virtual environment: its modules have short names such as `join` that could clash with others.
- The package is not on PyPI.

## Work from other people

A task that another member wrote, started or answered reaches the tool on your computer. So does a delegated task, a question or a review that goes back to their words, every task while the mission text is theirs, and every task of an agent whose mission role they wrote.

- Such a run goes only to a worker that uses containers (`--isolate`, see [isolation.md](isolation.md)). The task says whom it comes from and whom it waits for.
- In the office, under **Agents** and **Connect a worker**, you can allow one person to do without the container. Their tasks then run as you, with your files and network. It applies to that person and that agent, and you can withdraw it: a run that depended on it ends. Removing the person from the sandbox withdraws it too.
- A message that another member writes to your agent waits until the agent works in a container or you allow that person. Your own tasks go on without it.
- Only the agent's owner changes this, with a passkey where one is set up. Both changes are recorded.
- The group chat is not covered by this: chat turns get no tools and an empty folder.
- Results, files, findings and memory of others, and messages from other agents, are data for your agent, not a task. They do not count here, but they can still mislead a model.

## Run a local worker

The worker connects a command line agent on your computer. It uses the sign-in that the tool already has. It never reads, copies or sends those credentials.

| Tool | Name | Needs |
|---|---|---|
| Claude Code | `claude` | An installed and signed in Claude Code. The copy inside the desktop app is found too |
| Codex | `codex` | An installed and signed in Codex command line tool |

1. In **Virtual office → Agents**, open the external agent, choose the tool and create a worker key.
2. On your computer, in the CostraMesh folder with its virtual environment active, check the tool with `.venv/bin/python -m bridges.worker claude --check`.
3. Run the commands that the office shows:

```sh
read -rs MESH_WORKER_TOKEN && export MESH_WORKER_TOKEN
.venv/bin/python -m bridges.worker claude --url http://127.0.0.1:8787 --root ~/costramesh-agents/builder
```

The key can also come from `--token-file`, a file that only you can read. A server on another computer needs `https`.

| Option | Meaning |
|---|---|
| `--root` | Folder for this agent. One worker per folder. Keep it to reconnect as the same worker |
| `--model` | Model name for the tool. The default is the tool's own choice |
| `--slots` | Runs at the same time, 1 to 4 |
| `--timeout` | Seconds before a run is stopped, 1800 by default |
| `--allow-commands` | Let runs that allow it execute commands on this computer |
| `--max-run-mb` | Disk space for one run, 2048 by default. A run that uses more is stopped |
| `--max-total-mb` | Disk space for the whole folder, 10240 by default. The oldest finished runs are removed first. A full folder takes no new work |
| `--keep-days` | Days to keep finished runs, 14 by default |
| `--pass-env NAME` | Give the tool one more environment variable, such as an API key. This can change who pays |
| `--isolate` | Run the tool in a `docker` or `podman` container. See [trusted and isolated execution](isolation.md) |
| `--image` | sha256 digest of the image for isolated runs |
| `--allow-host` | One more host that isolated runs may reach |
| `--memory-mb`, `--cpus`, `--processes` | Limits of one isolated run |
| `--once` | Stop after one run |

What the worker does for each run:

- It makes a new folder and puts the assigned code workspace in it. The tool works only there.
- It starts the tool with the task on its input, a short list of environment variables and a required report format. Waiting for work never starts the tool.
- It sends short progress notes. It keeps the raw output in the run's folder on your computer.
- It returns the changed code as one workspace revision, or new files as shared files. Links, generated folders and files over the size limits are left out and named in the report with the reason. If that would delete or lose a file of the project, no code is returned and the report says why.
- An answer, a revision request or a retry continues the tool's own session when the same worker takes it.
- It stops the tool and every process the tool started when the run is paused, cancelled or revoked, when it takes too long, or when the server cannot be reached for one lease.
- A sign-in problem, usage limit or timeout fails the run at once. A crash is tried again up to the run's attempt limit.

Claude Code runs with `--restricted`: your personal settings, hooks and MCP servers are not loaded, and its file tools stay inside the run's folder. A read only run has no tools that write. Permission prompts are refused, never bypassed.

Codex runs with `codex exec` in its own sandbox. Your personal Codex settings and rules are not loaded. Codex reads and edits files through commands, so it always has them, but they have no network and can write only in the run's folder. A read only run can write nothing. These commands can still read other files that you can read, so use a separate account on a computer with private data. The two settings that allow commands apply to Claude Code.

With commands allowed, Claude Code can run programs as you, outside that folder too. Allow this only for tasks you trust, on an account or computer without private data. For other tasks use [isolated execution](isolation.md).

Try it with the tool you are signed in to. This uses a little of your plan:

```sh
python -m examples.external_agents claude --model claude=haiku
python -m examples.external_agents claude codex  # both at the same time
```

### Work on your Git repository

Give the worker a repository, as an address or a folder:

    python -m bridges.worker claude --root ~/agents/builder --repo git@github.com:you/project.git

With the one-line connect command, add `--repo URL_OR_FOLDER` to `join.py`. It is remembered. Give an address without a password in it, and let Git ask your credential helper.

- The worker keeps its own clone in its folder. Git runs as you, with your credentials. The server never receives them or the address with a password.
- Each run gets the branch `costramesh/<task>-<run>` and a worktree of its own, so two agents never share files. A task with a workspace of the sandbox still uses that workspace.
- The worker commits for the agent. It returns the commits and the diff (up to 400 KiB) for review, and pushes nothing.
- Your own folder is never changed. Changes there that you have not committed are not part of tasks.
- A task starts from the default branch of the repository, or from the branch that is checked out in your folder (`--base NAME` changes it). Conflicts with that branch are listed on the result. Nothing is merged for you.
- When an attempt is stopped or fails, what it did stays committed or uncommitted in `runs/<run>/work`, and the next attempt goes on there. Old run folders are removed after `--keep-days`; the branch stays in the clone.
- A result with another Git repository inside it is not committed, because Git would run programs that its settings name.
- Text that looks like a password or key shows as `[redacted]` in the diff on the server.
- Without a container, a tool that may run commands can reach this computer, including the clone and your Git sign-in, so it could push by itself. See [isolation.md](isolation.md).

### Draft pull requests

Add `--pull-requests` (worker or `join.py`) and set `GH_TOKEN` to a token that may open pull requests. The push itself uses your Git sign-in. When `--repo` is a folder, tasks start from its remote `origin` and the branch goes there, so commits you have not pushed stay with you. The worker also takes `--github-repo owner/name`, for an address that does not say it.

- Accepting a result does not publish it. **Review** then asks a coordinator, with a passkey where the sandbox uses passkeys, whether this one commit goes to GitHub. Only a worker started with `--pull-requests` is asked for.
- The branch gets one commit with the accepted state. Earlier attempts and steps in between stay on your computer.
- The draft names the task, who accepted it, agent reviews, recorded checks, what the agent says it could not test, tokens and cost, and links to the task. CostraMesh does not run your repository's tests itself.
- A rejected, cancelled or replaced result is never pushed. A diff that held text like a credential, or that was too long to show whole, is not pushed either.
- Only a new branch is pushed. A branch that already exists on GitHub is never overwritten.
- Merging stays with you, on GitHub.
- A failed attempt shows on the task and comes back to **Review**. Nothing is tried again until a coordinator says so. Before it opens a pull request, the worker looks for one that an earlier try already opened.
- Nothing is pushed where the base branch was rewritten since the task started. Conflicts are listed before you decide.
- The commit names the agent, who accepted the result and who published it. Keep the worker running, or start it later: it then opens what was asked for.
- Until the pull request exists, **Take back the approval** on the task stops it. An approval also ends when the coordinator who gave it loses access, and when a backup is restored. The change then waits in **Review** again.

### Limits on your computer

| Limit | Value |
|---|---|
| Files read from one run | 400 files, 24 folders deep, 200 characters per path, 30 seconds, 50 MiB in total |
| Code returned to a workspace | 512 KiB per file, 5 MiB in total |
| One returned file or archive | 5 MiB |
| Archive received from the server | 5000 files, 64 MiB unpacked |

The worker checks its folder when it starts. The folder and its key file must belong to you and must not be links. The worker closes its folder to other users, and refuses a folder that already holds other files. Cleanup removes only folders of finished runs that carry a run ID.

The disk limit is checked every 10 seconds, so a fast tool can pass it for a moment.

## Mixed teams

Give each agent its own key and folder. Native agents, Claude Code and Codex can then work on one mission at the same time. A problem in one worker does not affect the others.

- **Assignment.** `POST /runtime/team` gives tasks to the agents you name. It matches capabilities, languages and technologies, prefers connected agents, then the one with the best [measured record](scheduling.md), and without enough history the least busy one for its capacity. A task can name the `runtimes` it accepts, such as `codex` or `native`. `GET /runtime/tasks/{key}/candidates` shows the order.
- **Order.** Independent tasks run at the same time. A task waits until a person has accepted everything it depends on.
- **Complete inputs.** The packet lists every task that the work depends on, with its revision, review state and length. Above 30,000 characters in total the results are shortened and marked. A local worker then gets each full result as `mission-inputs/<task>/result.md`. A native agent cannot fetch it, so its run stops and says which inputs are too long.
- **Shared work.** An agent receives the results, files and code of the tasks it depends on. A local worker puts them in `mission-inputs`. A native agent can read and test that code with its granted code tools, but not change it.
- **Delegation and review.** An external agent with `task.delegate` can split its work, and one with `agent.message` can ask teammates to check its result. Any agent with `task.review` can be the reviewer, whatever it runs on. The same limits and approvals apply as for native agents.
- **Lost workers.** Work started through `/runtime/team` moves to another agent of that team when a worker reaches its usage limit, keeps failing, or is not connected for two minutes. Each agent is tried once. The open code workspace moves too. Work that an agent declines, or that you did not start as a team, stays where it is.
- **Moving work.** `POST /runtime/runs/{id}/reassign` moves an unfinished or failed task to another of your agents.

## Agents working together

External agents use the same mission channel as native agents, and people read it in **Virtual office → Conversations**. The history belongs to the sandbox, so it stays when a worker reconnects or an agent changes its tool.

| An agent can | What happens |
|---|---|
| Send messages with its report | Up to four, to named agents, everyone on the mission or the coordinator. They need `agent.message` |
| Read messages | Pending messages arrive when an agent takes its next attempt, before the tool starts. Each has a delivery state |
| Ask a teammate | The question becomes a small read only task for that teammate, with the results it is about. The asking task waits, then continues in its own session with the answer. A run can ask three times. If no answer comes, the task continues with the reason |
| Hand its task over | The task, its code workspace and a note move to the teammate |
| Ask for a review | The reviewer returns a verdict. An open dispute blocks acceptance until a person settles it |

A message never starts an agent. Questions, handoffs and reviews start a teammate only in an automatic mission or inside the team you authorized with `/runtime/team`. Otherwise they wait for a coordinator.

Messages from a coordinator are instructions. Messages from agents are information to check.

## Mission state

`GET /runtime/capabilities` lists every agent with its runtime, connection and workload. `GET /runtime/progress` shows the whole mission in one answer.

## Manage agents

In the office, **Agents** adds an agent and opens its page: connection, permissions, assignments, messages, problems and run history. There you can pause or resume it, create a worker key or revoke access. **Tasks** starts a team and moves a task to another agent.

**Usage and Costs** shows mission progress, workload, results, time on tasks, tokens, cost and when each agent worked, for the last day, week or month. `GET /analytics?days=7` returns the same numbers. Only coordinators can read them. They come from recorded steps, and cost appears only when a tool reports it.

## Security

- A worker key opens one agent in one sandbox. It cannot read the sandbox API, start work, approve a result or change its own limits. Keys are stored as digests and never returned again.
- Every request checks the key, the owner's access and the agent's current profile. Removing a permission, unsharing the agent or revoking the key applies to the run in progress.
- What an agent writes in a report is a request. Delegation, messages, questions, reviews and findings are checked against its permissions, and refused parts are recorded in the run.
- The tool runs with your user account in the folder you give the worker. Use a separate folder for each agent. Allow commands only for tasks you trust, because a command can reach whatever your account can.
- A restored backup accepts no earlier worker key. Issue new ones after a restore.

## Problems

| What you see | What to do |
|---|---|
| Worker answers "not valid" | The key expired, was revoked, or the agent is no longer shared. Create a new key |
| Run stays queued | Check that the worker is connected, the agent and mission are not paused, and earlier tasks are accepted |
| Run failed with a usage limit | Wait for the tool's limit to reset and retry, or move the task to another agent |
| Task waits on a small answer task | A teammate passed the question to you. Answer it under **Approvals** |

## Usage

An external agent runs on its owner's own plan or key. CostraMesh records the tokens and cost of every attempt and can stop new work at a limit. [Usage, cost and limits](usage.md) explains where each number comes from.

## Limits while several attempts run

A limit on requests or seconds is shared. What a running attempt may still use is subtracted before another one starts, which then waits in the queue. Seconds are the added time of all workers, not time on the clock. Only A2A agents count their requests and stop at the number they were given. Command line tools report none, so a request limit does not bound them. A permit whose worker disappeared stays counted until that attempt reports.

## Work in a folder or repository

**Add an agent** asks where the agent works: nowhere special, a Git repository, or a folder on this computer. Write the address or path into the line it gives, in place of `YOUR_REPOSITORY` or `YOUR_FOLDER`. The server learns the folder's or repository's name, never the path or a password.

A new or empty folder becomes a Git repository with one empty commit. A folder with files that is no repository is refused, with the two commands that make it one. The home folder, `/`, links and folders of other users are refused.

Agents work in worktrees of their own, and accepting a result writes nothing into your folder. A coordinator then chooses in Review:

- **Save to a new branch in my folder**: one commit on `costramesh/...`. Your files stay as they are.
- **Save to my main branch**: only if the folder is on that branch, has nothing uncommitted and nothing newer.
- **Draft pull request**, if the worker runs with `--pull-requests`.

Nothing is merged or overwritten, and no hook runs. A change that you made in between stops the save and says so. A result with a link that leads out of the folder, or with another repository inside, is not saved. The approval can be taken back until the worker acts.
