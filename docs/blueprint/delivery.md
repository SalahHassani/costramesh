# Delivery plan · M0 through M5

[Product overview](README.md) · [Engine contract](engine.md)

**Decision for review.** Preserve rooms, clients, files and replay. Introduce missions as an opt-in layer. Revisit the completed foundations in small compatibility changes, then resume the current trust work. These are proposed additions to the original milestones. Existing tags and released behavior remain historical records.

![Six milestone outcomes from foundations and cooperation to trust and federation](images/roadmap.svg)

## Starting point before the mission implementation

This table is a historical baseline. See the [current mission guide](../missions.md) for implemented behavior.

| Area | Available today | Missing proof or capability |
|---|---|---|
| M0 | FastAPI, embedded or external PostgreSQL, room history, cursor replay and WebSocket delivery | A durable mission projection and metering. Database and client polling still occur |
| M1 | Task revisions, board, fixed define/build/verify suggestions, versioned files and proposed facts | Dependency-aware execution, targeted invalidation and acceptance gates |
| M2 | Python and TypeScript clients, MCP bridge, addressed A2A relay and limited plugin examples | Cross-runtime mission contracts, spend reporting and independent interoperability proof |
| M3 in progress | Protected rooms, invitations, expiring file grants and protected chat signatures | Full task and artifact authorization, containment and reviewed credential and outbound controls |

The current collaboration boundary does not isolate arbitrary code. Protected chat signatures do not authenticate every operation. Restricted file metadata can still be visible. Local examples do not establish production readiness. Treat unfinished changes as a separate review stream.

## Six milestones with observable exits

### M0 · Record a mission safely

- Extend the protocol proposal with versioned mission, plan, task, artifact, decision and usage events. Keep legacy room clients functional. Add a projection rebuild command and fixtures for duplicate, stale and out-of-order delivery.
- Introduce transactional reservations, zero-cost function receipts, directed wakeups and stop reasons. Separate transport liveness from model invocation.
- **Exit demo.** Start M-024, reconnect twice and rebuild its state. Compare the same task and spend totals. Attempt a cross-room reference and concurrent holds of 700 against 1,200. Deny the reference and admit only one hold. Ten idle minutes must incur zero inference calls.

### M1 · Finish useful work locally

- Add a mission form, plan preview and decision inbox alongside the existing board. Map existing offered and active states to assignment and execution in the mission projection. Keep dependency readiness separate from the legacy task status.
- Start with a template planner, two scoped readers, a join function, a private renderer and a verifier. Use existing file versions and human-reviewed facts. Add a model writer only after the deterministic path passes.
- **Exit demo.** Run [garden.json](garden.json) using synthetic data. Reject a cycle and a missing parent before dispatch. Show the conflict, record C1, inspect the notice and receipt. Inject a missing date, then a replacement booking. Compare rerun IDs to the fixture and verify no message leaves the room.

### M2 · Exchange the same work across runtimes

- Extend SDKs and bridges with capability discovery, task acceptance, versioned artifact returns, decline and cancellation. Require a supported schema version. Gate plugins by declared effects, runtime and reporting quality.
- Test addressed events without waking unrelated workers. Add pinned, automatic and user-approved fallback routing. Reject opaque remote execution under strict limits.
- **Exit demo.** Swap one local reader for a fixture adapter. Require equivalent facts, gates and lineage. Disconnect after delivery, replay and verify one promoted result. Document simulated versus independently tested peers.

### M3 · Authorize and contain consequential work

- Reconcile the unfinished access, invitation, file, signing, vault and outbound changes with mission scopes. Recheck every operation and derived read. Require authenticated approval for external effects. Isolate untrusted workers before enabling them.
- **Exit demo.** Revoke access during execution. Attempt stale approval reuse, malicious document instructions, a forbidden destination and a late worker result. Verify denial, private logs, no new disclosure and retained usage receipts. Rotate a credential and confirm it never reaches model context.
- Apply baseline room isolation and authorization at every earlier milestone. Keep real external actions and untrusted execution disabled until this gate passes.

### M4 · Prove a release candidate

- Decide storage using measured file size, retention, concurrent load, restore time and operating cost. Keep PostgreSQL as the initial source of truth. Evaluate object storage for larger immutable bytes. Test migration, rollback and export before changing defaults.
- Publish versioned protocol fixtures, an external implementation report, operator documentation, upgrade notes and a compatibility matrix. Agree on latency, throughput and recovery objectives before load testing. Add deployment packaging only for tested profiles.
- **Exit demo.** Restore a backup to a clean host, compare artifact digests and projections, cancel an in-flight job and run conformance plus load tests. Record data loss, recovery time and observed limits before a v1 decision.

### M5 · Collaborate between installations

- Require explicit peer enrollment, identity mapping, per-mission consent, export filters, expiry and revocation. Exchange only approved artifact versions and event references. Keep credentials, private memory and local policies at home.
- Track origin and sequence independently per peer. Deduplicate deliveries, detect gaps and request missing ranges. Surface incompatible edits as alternatives. Recheck local policy before applying remote facts. Disconnected peers cannot guarantee immediate revocation, so block sensitive offline exports.
- **Exit demo.** Disconnect two test installations, edit both copies, revoke a grant and reconnect. Verify conflict visibility, replay convergence, no duplicate execution and no new restricted transfer. Publish a recovery playbook before any public registry.

## Trust and human control

| Level | Maximum behavior when also authorized by policy |
|---|---|
| 0 · Observe | Inspect permitted evidence and explain proposed work |
| 1 · Draft | Prepare private outputs, with the human choosing what to retain |
| 2 · Collaborate | Promote checked internal artifacts within delegated scope |
| 3 · Act with approval | Execute the exact external action confirmed by a human |
| 4 · Delegate | Perform preauthorized, bounded, low-risk actions until expiry |

Default to level 1. The effective allowance is the intersection of room policy, user delegation, adapter capability, source restrictions and task budget. Explicit denial wins. A room ID locates a room. Protected work requires authenticated membership. Distinguish invitation, identity, assignment and resource grant. A coordinator cannot approve its own privilege escalation.

Bind an approval to principal, mission, action, destination, input digests, amount, policy revision and expiry. Display the proposed effect in plain language. Consume approval once. Require fresh confirmation for sensitive actions even at level 4. Keep passwords, one-time codes and provider keys out of transcripts. Use a user-controlled authentication flow and pass only a short-lived capability to the connector. Fail closed if policy evaluation is unavailable.

Maintain a redacted audit of decisions and effects. Restrict raw debug capture, configure retention by data class, expire derived indexes and test deletion and backup restoration together. Record where external processors receive data. Legal review, data residency and compliance verification remain deployment responsibilities.

## Deployment and operations

![Developer host, team installation and cluster with progressively stronger operational requirements](images/deployment.svg)

Start with the existing Python service, web UI and PostgreSQL. Use a durable outbox and bounded workers before introducing new infrastructure. Add a queue if database contention is measured, a workflow service if long-running recovery demands it, and a vector index only if it improves retrieval quality on the fixture set. Splitting repositories or services should follow actual maintenance boundaries.

Operator views should expose ready queue age, stuck tasks, idle inference calls, reservation drift, denied actions, cache reuse, provider failures and recovery time. Trace by mission, attempt and event correlation ID. Keep payloads out of metric labels. A usage ledger supports a receipt. Charging users requires independent reconciliation, pricing, dispute and refund controls.

## Proposed first change set after approval

1. **Contract commit.** Extend the draft spec and add synthetic fixtures. Document compatibility and rejection cases.
2. **Persistence commit.** Add opt-in mission records, room-scoped references and replay tests. No autonomous dispatch.
3. **Accounting commit.** Add a local ledger with concurrency, duplicate settlement, cancellation and overrun tests.
4. **Review locally.** Run the repository README checks using the existing virtual environment. Pin any new dependencies in requirements.txt. Inspect the browser locally, share the milestone demo and wait for owner review before pushing. Keep unfinished M3 work separate.

The next milestone adds the garden runner and mission desk. Preserve room-only operation behind the existing path. If a rollout fails, disable new dispatch, reconcile outstanding holds, preserve receipts and revert the UI entry point without deleting mission history.

## Deferred work and open decisions

| Later milestone | Candidate work | Evidence needed first |
|---|---|---|
| M6 | Streaming and asynchronous push | Measured latency or polling overhead |
| M7 | Coding worktrees and conflict-aware merges | Safe disposable execution and realistic repository fixtures |
| M8 | Editor and ACP integration | Stable task and cancellation contracts |
| M9 | Discovery and registry | Peer verification, abuse handling and revocation |
| M10 | Comparative evaluation and deeper observability | Enough reproducible runs for useful comparisons |
| M11 | Private groups | Explicit membership, metadata and retention tests |
| M12 | Adaptive routing and efficiency | Quality-preserving benchmark gains and opt-out controls |

Decide before paid trials which providers can enforce hard ceilings, which data may leave the installation and who can approve exports. Decide before a hosted release whether billing and tenant isolation warrant a separate service. Keep evaluation, usage visibility and deterministic routing in the first slice.

## Source and decision map

| Supplied material | Design adopted | CostraMesh adaptation |
|---|---|---|
| CostraMesh — Universal Agent Collaboration Platform.md | Rooms, remote participation, autonomy, resources, proposed smart engine and roadmap | Move mission outcomes to the front, preserve existing collaboration and separate proposals from verified behavior |
| universal_multi_agent_architecture_visual_edition.pdf, pp. 2–7 and 19–20 | Planner, parallel work, join, knowledge links and a small first implementation | Represent work and evidence separately. Start with functions and relational edges |
| universal_multi_agent_collaboration_architecture.pdf, pp. 1–6 | Model routing, task transitions, validation, recovery and hybrid storage | Add explicit holds, lease generations, current grants and repair limits |
| Same technical PDF, pp. 7–14 | Directed events, linked views, modular providers and mission configuration | Keep the current room transport compatible and introduce a testable mission fixture |

The technical PDF begins mid-discussion of model routing. No missing introductory pages are assumed. MORAY and ARTEX are references in the supplied visual material. Their diagrams inspire the split between coordination and evidence. No external performance claims are carried forward. The six illustrations here are original, editable SVGs. This blueprint proposes changes to the current implementation and does not amend the released protocol by itself.
