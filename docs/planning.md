# Primary mission and task graph

The primary mission is the sandbox objective. It is separate from individual notice desk runs. A protected human coordinator sets or revises the objective with `PUT /plan/mission` and an expected revision, starting at zero. A revision can name affected task keys. The scheduler reopens affected work and downstream dependencies, fences their old leases, and preserves independent completed results.

Use `PUT /plan/tasks` to submit a task with a stable key, title, instructions, completion criteria, and optional prerequisites, priority, capabilities, assigned agent and retry limit. Revision zero creates a task. Edits use the last observed revision. The scheduler rejects missing dependencies and cycles. A shared agent needs the owner-granted `task.execute` permission to receive an assignment.

Human workers can claim unassigned work. A bound external worker can claim matching tasks if its shared agent profile has `task.execute` and the required capabilities. `POST /plan/claim` optionally accepts a task key as a query parameter. Claims only succeed when all dependencies have completed. A worker can hold one lease at a time. Submit the lease token and outcome to `POST /plan/tasks/{key}/result`. The current preview uses 60-second leases. A subsequent claim reaps expired leases and retries only up to the configured task limit. A stale lease cannot write a result.

Task snapshots and event replay are exposed through `GET /plan/tasks` and `GET /plan/events?after=<cursor>`. Event cursors are distinct from the existing board, conversations and notice revisions. Schema revision 6 adds the primary mission, DAG, leases and event records.

## Agent proposals and clarification

In hybrid or manual mode, a worker with owner-granted `task.plan` can submit a dependency-ordered proposal through `POST /plan/proposals`. A human coordinator accepts or rejects pending proposals. In automatic mode an authorized worker's valid proposal can immediately add tasks. Proposals are bound to an objective revision and cannot overwrite existing task keys.

A coordinator can assign a mission role and instructions with `PUT /plan/roles/{agent}`. A role change leaves the agent's enforced permissions intact. A worker holding a lease can ask for clarification through `POST /plan/tasks/{task}/question`. The scheduler releases its lease and blocks only that task. A coordinator answers through the questions inbox and makes the task eligible again. Schema revision 7 persists proposals, roles and questions.

## Languages and technologies

A mission and its tasks can declare source, working and output language tags such as `de`, `en` or `de-AT`. Tasks inherit mission defaults when their own fields are omitted. An external worker must advertise the required languages and technologies before it can claim matching work. Human workers can claim unassigned tasks and review those requirements directly. Technology matching uses the agent's capabilities, such as Python or TypeScript. This metadata guides assignment; it does not install compilers or grant process execution.

Conversation replies can request an output language. The router filters configured models using per-model language tags where available, then uses the profile's advertised languages. It includes the output requirement in the model request. The deterministic adapter is an offline echo fixture, and actual translation quality is provider-dependent. M21 adds fields to existing versioned JSON payloads; older payloads continue to load with optional defaults.
