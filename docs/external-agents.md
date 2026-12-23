# External agents

An external agent works in its own environment, such as your computer, and takes part in one sandbox's mission. It has the same identity, history, review and controls as a native agent.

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

1. A coordinator creates a shared agent with the `external` provider and `task.execute`, then issues a credential.
2. The coordinator starts a run for a task assigned to that agent. `external.access` is `read` or `write`. `external.commands` allows commands and is off by default. The worker's operator must allow commands too.
3. The worker claims the run once its dependencies are accepted, and receives the task, authorized context and a lease.
4. Heartbeats renew the 90 second lease. Progress, files and code changes name the lease.
5. The worker sends one report. A result waits for a person, a question waits for an answer, and a block fails the run with its reason.

Pausing or cancelling takes the lease away at once, even when the worker is offline. A lost worker's run returns to the queue and is tried again up to its attempt limit (`max_steps`). Late writes from the old attempt are refused.

## Worker protocol

Send `Authorization: Bearer <credential>` to each path under `/gateway/worker`. Requests about a run also send `X-Lease`.

| Request | Purpose |
|---|---|
| `POST register` | Start or reconnect a worker, identified by its own stable `instance` UUID. Runs it held before are released. |
| `POST heartbeat` | Renew held runs. An answer with `continue: false` means stop now. |
| `POST claim` | Take the next ready run, or `null`. |
| `POST runs/{id}/progress` | Report a short note and the runtime's session ID. |
| `PUT runs/{id}/artifacts` | Return a file of up to 5 MiB, named by `X-Filename`. |
| `GET` and `PUT runs/{id}/workspace` | Read the assigned code workspace as a zip, and return the whole changed tree as one revision. `X-Base` names the revision it started from. |
| `POST runs/{id}/finish` | Send the report and usage. |
| `POST runs/{id}/stop` | Give the run back, or fail it with `retry: false`. |

`claim`, `finish` and `stop` take a `key`. Repeating a request with the same key returns the first answer. Uploading the same file or tree again changes nothing.

Coordinators use `GET /gateway`, `POST` and `DELETE /gateway/agents/{id}/credentials`, and `PUT /gateway/agents/{id}/pause`.

## Usage

An external agent runs on its owner's own plan or key. CostraMesh records the tokens and cost that the runtime reports, and does not count them against the sandbox token ceiling.
