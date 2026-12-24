# Agent task runtime

An autonomous run advances one assigned mission task through a series of persisted actions. It uses the existing task graph, work lease, agent profile, model adapters and room token budget. The browser can disconnect while a run is active.

## Run a task

1. In a protected room, set an objective and create a shared agent with `task.execute`. Configure its model. Give the agent `knowledge.read` or `knowledge.publish` only if the task needs those permissions.
2. Assign a task with instructions and completion criteria to the agent. Its languages and capabilities must match the task.
3. Call `POST /runtime/runs` as a human coordinator who owns the agent. Include a stable request `key`, the `task` key, approved text `tools`, and `allow_provider: true` if you intend to use a model service. The request returns a durable run ID. It reserves no work outside this task.
4. Read `GET /runtime/runs/{id}` to inspect checkpoints and provider receipts. Use `POST /runtime/runs/{id}/control` with the current `version` to pause, resume, cancel, answer a question, review a submission, retry a failed step, or reconcile charges.
5. A submitted result enters verification. Evidence references must identify still-current shared findings available during the run. A human accepts the result against the task's completion criteria or requests a revision. Dependent tasks wait for acceptance.

The runtime sends the configured model a bounded task packet with objective, criteria, role, dependency outputs, recent checkpoints and explicitly permitted shared findings. The model returns one validated JSON action. At this stage the available tools are pure text operations. A model can never register a tool or change its own permissions.

## Recovery and accounting

Schema revision 11 adds agent runs and per-step receipts. A model claim and token reservation commit before provider I/O. The worker checks the room, member key, profile revision, credential version, task revision and step fence before applying output. Process interruptions retry offline steps within the step limit. An interrupted provider call stays indeterminate until a coordinator reconciles its token charge. The documented configured model adapters are required for unscripted reasoning. The deterministic provider echo exists for offline integration checks.

Each request to a model is checked just before it leaves: authorization, the request, token and dollar limits, and the rule for unknown cost, using the model actually being tried. So a fallback can be refused although the first choice was allowed. Refused requests still count as requests. A run whose budget is held by work in progress stays `ready`, uses no step, shows why under `checkpoint.budget_wait`, and looks again after a settlement or five seconds. Replies you ask for yourself answer with an error instead. A request whose outcome is unknown is never retried with another model.

## Planner and team dispatch

For hybrid and automatic missions, `POST /runtime/plans` sends the current objective, constraints, task keys and public team capabilities to a selected owner-controlled planner. The planner needs `task.plan`. A generated graph is checked for duplicate keys, missing prerequisites, cycles and unknown agents before entering the existing proposal inbox. Hybrid plans require human review. Automatic missions can opt in to accepting a validated plan at submission. A plan for a superseded objective cannot be published.

Use `GET /runtime/plans/{key}` to follow a submitted request and `POST /runtime/team` to queue a set of approved tasks. Team dispatch matches languages and technologies, considers active load and completed work, and uses the selected owner-controlled agents. Independent tasks may run in parallel. Tasks waiting for verified prerequisites do not consume model calls. The planner uses the existing generation queue, and task execution uses work leases. Schema revision 12 connects planning requests to model receipts and proposals.

## Knowledge, retrieval and review

Knowledge revisions can record a summary, category, linked mission tasks, confidence, expiry and a structured claim. Exact IDs and ranked PostgreSQL text search use current visible revisions. Optional similarity lookup accepts vectors generated in a trusted environment. Attach vectors to a specific version with `PUT /knowledge/{id}/vectors/{version}` and query with `POST /knowledge/similar` using the same model label and dimensions. CostraMesh makes no outbound embedding call for this workflow.

A coordinator reviews a shared version through its assessments endpoint. Invalidation removes it from retrieval while preserving its history. Runtime submissions recheck cited evidence when submitted and again when accepted. A background pass builds a shared summary with versioned references and flags similar wording or differing values for the same declared claim. These are review suggestions. They preserve all source claims and never inspect private entries. Schema revision 13 adds version metadata, review history, vectors and consolidation snapshots.

## Model routing and tool review

Profiles can describe a model's language coverage, input capacity, JSON action support, quality rank and optional operator-configured rates. The router filters incompatible models before sorting by suitability, relative price and recent outcomes for that agent. Only the explicitly configured provider and eligible model alternatives are used. Estimates use the text size and output allowance. Provider receipts report measured tokens and latency independently.

`GET /runtime/tools` lists the built-in tools and their input, output and permission contracts. Agent profiles set a tool ceiling. Run creation narrows it further. Set `review_tools` on a profile to require a coordinator to approve individual requests. Approval binds to the versioned run and exact pending tool input. A denied request returns to the model as a checkpoint. Tools never gain access to a provider credential.

## Artifact checks and task acceptance

Attach a shared file version to `file_checks` when defining a task. A coordinator can submit the immutable version to `POST /runtime/checks`. Checks use their own durable receipts but share the existing background worker. When a task's agent submits its result, acceptance requires a passing receipt for each declared check. Artifact input and compiler output stay outside the model request. The catalog is available at `GET /runtime/execution-profiles`.

Python source parsing and JSON validation are built in. JavaScript syntax and TypeScript type checks use fixed commands in locally provisioned pinned images when the operator sets `MESH_CHECK_CONTAINER` and the matching `MESH_JAVASCRIPT_CHECK_IMAGE` or `MESH_TYPESCRIPT_CHECK_IMAGE`. Supply an image ID or repository digest with the named compiler installed. The runner uses one read-only immutable artifact, no network, a read-only root filesystem, a non-root identity, resource limits and a timeout. It passes no environment credentials and stores a bounded diagnostic. It does not expose a shell or accept commands, paths or images from model output. Container deployment still requires an operator verification on the target host.


## Virtual office

Open **Virtual office** in a protected sandbox. The [office guide](office.md) explains its pages. The browser receives mission activity through the existing WebSocket and reads snapshots after reconnect. The server worker continues when the office is closed.

The browser defaults to protected, persistent creation. Existing wire clients retain their original sandbox creation defaults. The office uses the same grants and role checks as the underlying endpoints, and opens the existing tools for edits that already have dedicated screens.

## Teamwork, tools and coding workspaces (preview)

Agent permissions `agent.message`, `task.delegate` and `task.review` are off by default and can be set in Team tools. The office can approve or reject a proposed split of work, ask for a review, overrule a disputed review, stop a mission and accept it.

In **Conversations**, a coordinator can write to selected agents, a task, a role or the whole mission, and everyone can see which agents received each message. **Integrations** lists every registered tool, who may use it and the receipts of past calls. Requests that wait are under **Approvals**. Select the granted tools for each run under **Tasks**. The **Code** tab of **Files and Artifacts** uploads a zip project, gives an agent its own workspace, shows its changes and test results, and records the review. Tests need a runtime image that the operator configures.

| Need | API |
|---|---|
| Message agents, or read the mission channel | `POST` and `GET /runtime/messages`. Audiences are `selected`, `mission`, `task`, `role` and `coordinator`. |
| External agents | `POST /runtime/worker/messages` and `/runtime/worker/messages/receive` |
| Answer agent questions | `GET /plan/questions`, `POST /plan/questions/{id}` |
| Decide a delegation | `GET /runtime/delegations`, `POST /runtime/delegations/{id}` |
| Request and resolve a review | `POST /runtime/reviews`, `POST /runtime/reviews/{id}/resolve` |
| Enable and grant tools, read receipts | `/tools/registry`, `/tools/servers/{name}/discover`, `/tools/executions` |
| Upload a project and review patches | `/projects`, `/projects/workspaces/{id}`, `/projects/workspaces/{id}/review` |
| Stop a mission, accept it, read its state | `PUT /operations/stop`, `POST /operations/accept`, `GET /operations/state` |

An agent reads messages when its next step is prepared. A message never starts a run. Coordinator messages are instructions, and agent messages are information. Automatic missions accept valid delegations and start them only on agents of the same owner. Other modes wait for a coordinator. A disputed or unfinished review blocks acceptance until a person resolves it.

Tools need four separate decisions: a coordinator enables the tool, grants it to an agent and selects it for a run, and a person approves each side effect. An approval covers one exact request. When the outcome of a side effect is unknown, its receipt is `indeterminate` and the same request is refused for that task.

Agents change files only in their own workspace. A passed check counts only for the exact revision it ran on. Approval creates a new project version and refuses a stale base. Conflicting files are listed and never overwritten.
