# The agent contract

`GET /agents/{id}/contract` describes one agent, and `GET /agent-contracts` all agents of a sandbox. The form is the same for agents that CostraMesh runs itself, Claude Code, Codex, A2A services, ACP agents, apps with MCP and your own workers. It has `schema` `costramesh.agent-contract` and a `version`. A new field keeps the version. A field that changes its meaning raises it.

The server calculates the contract when you ask. Nothing in it is stored, so it cannot be out of date. Members of the sandbox can read it. Worker keys cannot.

| Part | What it says |
| --- | --- |
| `identity` | The agent's id, name and owner. It stays the same when the program, the model or the key changes |
| `runtime` | The program that runs it, its version, the model and every connected worker |
| `capabilities` | Four separate lists, explained below |
| `permissions` | Its rights and the tools it was given |
| `availability` | One state and the reason for it |
| `health` | How the last ten attempts ended, when it was last seen and when its key expires |
| `workload` | Running, queued and waiting runs, and how many it can work on at once |
| `formats` | What goes in and what can come back |
| `cancellation` | How a run is stopped, and what stopping cannot do |
| `usage_reporting` | Whether tokens and cost are known |
| `isolation` | Whether its tool can run in a container, and whether it does now |

## Four different questions

| List | Meaning |
| --- | --- |
| `declared` | Its profile or its worker says so |
| `verified` | A person or accepted work showed it, with this program and model, in the last 90 days |
| `granted` | The owner allows it |
| `available` | It would work now |

None of them follows from another. [What an agent can do](capabilities.md) has the details for each capability. `said_by_itself` lists the skills that a remote service names in its own description. They are shown and have no effect.

## States

| State | Meaning |
| --- | --- |
| `available` | It can take a task now |
| `busy` | It works on as many tasks as it can take |
| `online` | It is connected, but its profile does not allow tasks |
| `blocked` | A person must change something: it is paused, not shared, or has no provider key |
| `disconnected` | Nothing that runs it is connected |
| `revoked` | Its worker keys were withdrawn or have expired |

`health` is `healthy`, `degraded` when a third of the last ten attempts had a fault, `failing` after three faults in a row, or `unknown` before the first attempt. A result that a person refused is not a fault of the connection and does not count here.

## What each protocol gives

"Tested" means with a scripted partner over the real protocol. No service or agent of somebody else has been used yet. [Runs left to do](real-runs.md) has the steps.

| | Native | Claude Code, Codex | A2A 1.0 and 0.3 | ACP 1 | MCP app | MCP tools |
| --- | --- | --- | --- | --- | --- | --- |
| Finding out what it is | Profile | The program's version | The agent card | `initialize` | The bridge | `tools/list`, all pages |
| Signing in | Provider key | The tool's own | Bearer token, only to the address you gave | The agent's own | Worker key | Token of the operator |
| Permission | Tools by grant, writing by approval | Worker and tool limits | None on the other side. It gets text only | Answered for each request, inside the run's folder | By the server | By grant and version, writing by approval |
| Status | Steps | Progress notes | Asked for, with growing pauses | Session updates | `report_progress` | The receipt |
| Cancelling | Before the next step | Its processes end | `CancelTask`, the other side decides | `session/cancel`, then its processes end after five seconds | At the next contact | Before the call only |
| Time limit | Per step | `--timeout` | `--timeout`, then a cancel | `--timeout` | The lease | 30 seconds or less |
| Limits of the computer | None needed | A container, or `--memory-mb` and `--processes` | None needed | 4096 MiB and 512 processes | The app's own | The other side |
| Files back | Yes | Yes | Up to 40, each up to 5 MiB. Links are not opened | Yes | Up to 5 MiB each | Text only |
| Checking answers | Schema | Schema | Shape and size | Shape, size and path | Schema | Input and output schema |
| Usage | Tokens, estimated cost | Tokens, reported cost where the tool gives one | Unknown | Unknown | Unknown | None |

A tool of an MCP server is compared with what you allowed right before each call. If its description or a schema changed, the call is not made, and somebody must look at the tool again.

## Limits that remain

- The state comes from a signal every 20 seconds. A worker that just lost power counts as connected for up to 45 seconds.
- Without a container, memory and processes are measured every two seconds. A program can go over the limit between two looks. Use a container for a program that you do not trust.
- A process that leaves its group and loses its parent before the run ends can stay behind. A container ends everything.
- An A2A service that is behind one address for several customers may need a `tenant` in each request. The client does not send one.
