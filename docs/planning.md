# Primary mission and task graph

The primary mission is the sandbox objective. It is separate from individual notice desk runs. A protected human coordinator sets or revises the objective with `PUT /plan/mission` and an expected revision, starting at zero. A revision can name affected task keys. The scheduler reopens affected work and downstream dependencies, fences their old leases, and preserves independent completed results.

Use `PUT /plan/tasks` to submit a task with a stable key, title, instructions, completion criteria, and optional prerequisites, priority, capabilities, assigned agent and retry limit. Revision zero creates a task. To start from a finished shape, use a [mission template](templates.md). Edits use the last observed revision. The scheduler rejects missing dependencies and cycles. A shared agent needs the owner-granted `task.execute` permission to receive an assignment.

Human workers can claim unassigned work. A bound external worker can claim matching tasks if its shared agent profile has `task.execute` and the required capabilities. `POST /plan/claim` optionally accepts a task key as a query parameter. A task starts only when the results it depends on are accepted. A task saved with `"inputs": "provisional"` may start on finished but unaccepted results. Its packet marks them, and it cannot be accepted before they are. Tasks created before schema revision 40 keep this provisional behaviour. When a result stops being accepted, so does everything built on it. A worker can hold one lease at a time. Submit the lease token and outcome to `POST /plan/tasks/{key}/result`. The current preview uses 60-second leases. A subsequent claim reaps expired leases and retries only up to the configured task limit. A stale lease cannot write a result.

Task snapshots and event replay are exposed through `GET /plan/tasks` and `GET /plan/events?after=<cursor>`. Event cursors are distinct from the existing board, conversations and notice revisions. Schema revision 6 adds the primary mission, DAG, leases and event records.

## Agent proposals and clarification

In hybrid or manual mode, a worker with owner-granted `task.plan` can submit a dependency-ordered proposal through `POST /plan/proposals`. A human coordinator accepts or rejects pending proposals. In automatic mode an authorized worker's valid proposal can immediately add tasks. Proposals are bound to an objective revision and cannot overwrite existing task keys.

A coordinator can assign a mission role and instructions with `PUT /plan/roles/{agent}`. A role change leaves the agent's enforced permissions intact. A worker holding a lease can ask for clarification through `POST /plan/tasks/{task}/question`. The scheduler releases its lease and blocks only that task. A coordinator answers through the questions inbox and makes the task eligible again. Schema revision 7 persists proposals, roles and questions.

## Languages and technologies

A mission and its tasks can declare source, working and output language tags such as `de`, `en` or `de-AT`. Tasks inherit mission defaults when their own fields are omitted. An external worker must advertise the required languages and technologies before it can claim matching work. Human workers can claim unassigned tasks and review those requirements directly. Technology matching uses the agent's capabilities, such as Python or TypeScript. This metadata guides assignment; it does not install compilers or grant process execution.

Conversation replies can request an output language. The router filters configured models using per-model language tags where available, then uses the profile's advertised languages. It includes the output requirement in the model request. The deterministic adapter is an offline echo fixture, and actual translation quality is provider-dependent. M21 adds fields to existing versioned JSON payloads; older payloads continue to load with optional defaults.

## Background execution and recovery

Model reply submission returns a queued receipt. Poll the conversation runs endpoint for progress. The server worker leases jobs through PostgreSQL, records a dispatch fence before provider I/O and checks membership, profile revision, credential version and room policy again before publishing a result. Browser disconnection does not cancel queued work. After an interruption, deterministic jobs can retry. Hosted calls already claimed before a failure become indeterminate and retain their token reservation for reconciliation.

External workers can extend a live task lease through `POST /plan/tasks/{key}/heartbeat?lease=<token>`. The background worker reaps expired leases even without new claims. External task integrations must treat a lease as a fence for writes and use their own idempotency mechanisms for effects outside CostraMesh.

A human coordinator can schedule an installed integer WebAssembly tool with `POST /plan/tasks/{key}/wasm` and an argument. The worker starts it only once dependencies are satisfied and pins the module bytes to the submitted tool. The existing Wasmtime limits apply to input size, fuel, memory and instances. The module gets no host imports, filesystem or network, and returns a signed integer as the task result. This execution profile covers small pure functions; repository builds and shell processes remain outside it. Schema revision 10 adds the durable execution queue.

## Mission workspace

In a protected sandbox, open **Mission plan** to create the objective, add dependency-aware tasks, claim work, review proposals and answer clarification requests. The **Activity** tab replays the mission event stream. **Usage** shows the local token ceiling and outstanding reservations. Overview links return to files, participants, Team tools and membership settings.

The browser opts in to `mission-events` on the existing WebSocket, with a separate `work_cursor` for reconnect. The main chat and legacy task cursors are unchanged. The Agents tab refreshes availability while open. Working, reserved, waiting and error reflect the current lease, queue or most recent execution, while an external agent with no recent heartbeat shows as offline.
