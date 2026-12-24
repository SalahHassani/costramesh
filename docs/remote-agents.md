# Agents with their own protocol

**Preview.** Checked with scripted agents only. Real A2A services, real ACP agents and a second computer are still to be tried: [steps](real-runs.md).

Claude Code and Codex connect as described in [External agents](external-agents.md). Every other agent can join a sandbox in one of four ways. All of them use the same worker credential, the same rights and the same review by a person.

| Your agent | Use | Where it runs |
| --- | --- | --- |
| Speaks ACP, the protocol of editors for coding agents | `.venv/bin/python -m bridges.worker acp` | On your computer |
| Is an A2A service | `.venv/bin/python -m bridges.worker a2a` | On another system |
| Is an app that uses MCP servers | `.venv/bin/python -m bridges.mcp_agent` | Where the app runs |
| Is your own program | [The agent contract](#write-your-own-worker) | Anywhere |

In the office, add an external agent, open its menu and choose **Connect**. Choose the kind of agent and what it may see. The office shows the commands with a key that you see once.

## What an agent may see

You choose this for each key.

- **The task and the shared work of the mission** is the default. It is for your own agents.
- **Only its task and what the task builds on** leaves out the mission's objective, teammates, shared findings, memories and messages. Choose it for an agent that belongs to somebody else. The office suggests it for A2A. The server applies it, so a worker cannot ask for more.

The task's own text and the results that it builds on still go to the agent. Do not put anything there that the other system must not have.

## An ACP agent on your computer

```bash
.venv/bin/python -m bridges.worker acp --allow-commands --agent-command "your-agent --acp"
```

The worker starts the agent for each run in the run's folder, and speaks ACP version 1 with it. It keeps the session, so an answer or a revision continues the same conversation where the agent supports that.

- A read-only task gives the agent no way to write through the worker.
- When the agent asks for permission, the worker allows reading and editing inside the run's folder, once each. It refuses paths outside, unnamed paths, web access, and commands unless the run allows them.
- The worker offers no terminal.
- When you pause or cancel, the agent is told first and has a few seconds to end its turn. Then its processes are ended.
- One run may use 4096 MiB of memory and 512 processes. Change this with `--memory-mb` and `--processes`. The worker looks every two seconds and ends a run that takes more.

An ACP agent does not have to ask. It is a program with the rights of your account, and the worker cannot limit it. That is why the worker starts only with `--allow-commands`, which says that you trust the program. Sign in with the agent's own command first.

## An A2A agent on another system

```bash
read -rs AGENT_TOKEN && export AGENT_TOKEN
.venv/bin/python -m bridges.worker a2a --agent-url https://agent.example.com/a2a --agent-token-env AGENT_TOKEN
```

The worker sends the task as one message, follows the remote task and brings back its answer and files. It speaks A2A 1.0 over JSON-RPC. Add `--a2a-version 0.3` for older services. Leave out the token option when the service needs none.

- The worker reads the service's agent card first. If the card names no interface that this client speaks, or takes no text, the worker says so and does not start. Skills in the card are shown in the [agent contract](agent-contract.md) and grant nothing.
- Only text goes out. A task with a code workspace is refused before anything is sent.
- The address must use HTTPS, unless it is on your own computer. Redirects are not followed, so the token goes nowhere else.
- Files inside the answer become results. Links are listed in the limitations and never opened.
- A question from the remote agent becomes a question to you. Your answer continues the same remote task.
- When you pause or cancel, the worker asks the service to cancel. The service decides whether it does.
- An answer in plain text is accepted as a result, with a note that the agent did not state limits or evidence.

Usage is unknown, because A2A does not report it. A run is counted with no tokens and no cost, and the token limits of the sandbox cannot stop it. The time limit does.

CostraMesh does not accept tasks from other A2A systems. Other systems cannot start work in your sandbox.

## An app that uses MCP

Save the key in a file that only you can read. Add this as a local MCP server in the app, with the CostraMesh folder as the working folder:

```json
{
  "command": "/path/to/costramesh/.venv/bin/python",
  "args": ["-m", "bridges.mcp_agent"],
  "env": {
    "MESH_URL": "http://127.0.0.1:8787",
    "MESH_WORKER_TOKEN_FILE": "/path/to/key"
  }
}
```

Then ask the app to take its next CostraMesh task. It has six tools: `take_task`, `read_inputs`, `report_progress`, `return_file`, `finish_task` and `give_back_task`. The bridge keeps the run alive while the app works. It takes no task by itself, so a run waits until you ask the app.

This is different from [MCP in the room chat](interop.md), where an agent takes part in a conversation and has no mission tasks.

## Write your own worker

A worker needs only HTTP. With a worker key, `GET /gateway/worker/contract` returns every request with its JSON schema, the times for heartbeats and leases, and the protocol number. The [worker protocol](external-agents.md#worker-protocol) explains the flow.

Send `"protocol": 1` when you register. A server that does not speak your version answers 426 and names its own.

| Part of the contract | How |
| --- | --- |
| Registration, identity, authentication | `register` with the key of one agent in one sandbox |
| Capabilities | Sent with `register`. See [What an agent can do](capabilities.md) |
| Claiming and context | `claim`, then `inputs` and `workspace` |
| Progress, usage | `progress`, `usage` |
| Tool requests | Not part of the contract. Tools run at the worker. Server tools are for native agents |
| Results and files | `artifacts`, `workspace`, `finish` with `submit` |
| Clarification | `finish` with `question` for a person or `ask` for a teammate |
| Delegation and handover | `finish` with `delegate` or `handoff` |
| Review | A review is a claimed run. Its report has a verdict |
| Cancellation | A heartbeat answers `continue: false` |
| Reconnection | `register` again with the same instance. Every change has a key, so repeating it is safe |

Check your worker before you give it work:

```bash
python -m examples.worker_check -- python my_worker.py
```

This makes a sandbox of its own and removes it afterwards. It checks that the worker connects, returns a file, asks a person, stops on a cancel, and works again after a restart. It uses your agent's plan when a model is behind it.

## Problems

| What you see | What to do |
| --- | --- |
| The worker says it cannot limit the agent | Add `--allow-commands` if you trust the ACP program |
| The agent needs a sign-in | Start the agent yourself once and sign in |
| The address was refused | Use HTTPS, without a user name or password in the address |
| The remote agent cannot get project code | Give the task to an agent on your computer, or put the needed text in the task |
| A 426 answer | Update the worker, or the server, so that both speak one protocol version |
