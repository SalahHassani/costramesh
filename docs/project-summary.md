# CostraMesh · Project summary through the M7 preview

[AI handoff](../HANDOFF.md) · [Run locally](../README.md) · [Target architecture](blueprint/README.md) · [Roadmap](blueprint/delivery.md)

## Where the project stands

CostraMesh is a local workspace where humans and software agents can divide work, reconcile evidence and deliver a result for human review. The main design goal is to **spend inference only where judgment adds value**. A human should be able to tell what ran, which sources supported the result, why a decision was needed, what it cost and what can safely happen next.

**M0–M6 have working local implementations. M7 has a fixture-based preview.** Five later milestones remain, M8–M12, alongside M7 integration work. The initial M0–M5 scope has a runnable demonstration for each milestone. Some original release criteria remain open. The count gives equal weight to small and large milestones, so it cannot estimate engineering hours, production readiness or remaining calendar time.

| Question | Current answer |
|---|---|
| Can two humans and agents work together today? | Yes, locally through the web app, SDKs and scoped adapters. |
| Can a mission finish without a paid provider? | Yes. The notice template uses deterministic functions and human review. |
| Can the system take any goal and autonomously plan, code, test and deploy it? | No. The executable mission graph is specific to notices. The general task board has a separate, fixed three-stage planning helper. |
| Does the sandbox safely execute arbitrary repositories? | No. Rooms provide collaboration boundaries. The limited WebAssembly tool is the only built-in user-code runtime. |
| Can two installations share work? | They can exchange explicitly approved notices on trusted loopback peers. Each retains independent authority and data. |
| Is the project ready for public production use? | No. It remains a single-process preview with release, security and operations work outstanding. |

## A complete mission in practice

A coordinator creates a protected room and opens Mission desk. Two event records agree about the venue and date but disagree about the start time. The coordinator authorizes reading those records and drafting a notice. Sending it is outside this mission.

1. **Read A and B.** The server pins source versions. Local readers parse the records independently. In a protected room the owner may delegate B to an authorized agent. That agent receives the second CSV and task metadata. It must return the exact fields. The server verifies them independently.
2. **Resolve C.** Matching rows advance automatically. On disagreement, work pauses for a named human choice and a reason. No model is paid to wait or repeatedly debate the same facts.
3. **Draft D.** The renderer uses the selected row and the owner's instruction. The draft stays private. A newer source makes the old decision stale.
4. **Verify E.** Six checks cover completeness, exact rendering, consistency, evidence linkage, preview and format. The owner can inspect the result and download the draft and receipt. These checks verify the template. They do not prove that the real event occurs at the selected time.
5. **Recover selectively.** A malformed draft can receive one repair of D and E. A changed B invalidates B, C, D and E while leaving A reusable. A revoked grant blocks dependent access. Replaying a receipt must never send a message or invoke a provider.

The [fixture](blueprint/garden.json) separates example inputs from test-only answers. The [mission guide](missions.md) describes the current implementation. The longer [engine proposal](blueprint/engine.md) includes future features. Its token savings example is illustrative. No measured percentage saving across general agent workloads has been established.

## What each milestone delivered

| Stage | Implemented and demonstrable | Remaining boundary |
|---|---|---|
| M0 · Foundation | Temporary rooms, ordered chat history, reconnect cursors, idempotent commands, owner controls, PostgreSQL, event replay and internal budget reservations | Open-room names are self-declared. Usage reservations do not control independently billed providers. |
| M1 · Collaboration | Task assignment, handoff, blocking, submission, review, versioned files, memory review, mission desk, two-source workflow, targeted repair and receipts | Board tasks and missions remain separate. A second real template is needed before generalizing the planner. |
| M2 · Interoperability | Python and TypeScript SDKs, MCP tools, addressed A2A relay, built-in plugins, typed reader jobs and explicit fallback | Local examples establish behavior for tested clients. Wider third-party interoperability remains unverified. A2A chat relay does not transport private missions. |
| M3 · Trust | Protected membership, expiring keys, one-use invitations, role checks, signed protected chat, file grants, encrypted provider-key storage, one-use external approvals | The server is trusted. File metadata can be visible. Chat signatures do not cover all actions. General-purpose isolated execution and external security review remain open. |
| M4 · Release engineering | Schema guard, reversible indexes, readiness endpoint, embedded backup and restore, integrity checks, failed-restore quarantine, SDK-free protocol probe, load test and operator guide | Compose could not run locally under the available Podman namespace. Second-host recovery, an independent team's client, sustained mixed load, production packaging and a 1.0 freeze remain open. |
| M5 · Federation | Mutual pairing, owner consent per notice version, directional pull, ordered pages, withdrawals, conflict visibility and an offline two-installation drill | One notice thread per linked room. No public registry, trusted cross-organization deployment or automatic replication of rooms. Previously copied data cannot be recalled. |
| M6 · Async work | Progress meters, partial results, durable task events, blocking mention and task waits, reconnect support, signed wake signals, bounded retries and idle read connection reuse | One local listener per installation. A running listener is required. Delivery can repeat or exhaust its retries. The live board and workspace still use polling. |

## Architecture and data boundaries

The browser and SDKs join through the WebSocket API. HTTP operations use the live session authorization. FastAPI coordinates authorization and domain operations. PostgreSQL stores authoritative state. The embedded local profile starts its own database. An external database is optional. No separate queue, workflow engine, vector database or cloud account is required for the local workflow.

| State | Ordering or identity | Important behavior |
|---|---|---|
| Chat | Room and message cursor | Mentions are visible to the room. A cursor can have gaps. |
| Board | Task ID, revision, request key and task event cursor | A stale revision cannot overwrite work. The snapshot provides current actions. Progress events remain in history. |
| Missions | Room, mission ID and contiguous revision | Historical patches reconstruct state. Access, expiry and freshness are evaluated again on reads. |
| Artifacts | Room, file ID and version | Uploaded bytes are immutable. Current grants determine future reads. |
| External actions | Applicant, request ID, stored parameters and expiry | Protected approval is consumed before I/O. A timeout requires reconciliation before another attempt. Direct owner calls are separate. |
| Peer exchange | Link, direction and sequence | Cursors have independent meanings on each side. Imported text never executes a task. |
| Wake delivery | Subscription channel and delivery ID | A signal carries a reference only. The worker authenticates and resumes from its own durable checkpoint. |

The most important distinction for future work is between **permission to see something, permission to act on it and evidence that an action succeeded**. Keep those separately auditable. Never grant a new tool permission because a document or model response asks for it.

## Evidence and limits

- The M4 drill compared a synthetic 1 MiB file, a mission projection and message history. Restore into a new local directory took about 1.70 seconds. Recovery cancelled a reader job and invalidated a pending external authorization. The drill did not prove recovery on a different host.
- The M5 exercise stopped each of two local servers in turn. Concurrent notice edits remained visible, a withdrawn queued version stayed withheld and repeated sync did not create work. A human-published revision resolved the conflict.
- The M6 wake demo deliberately returned HTTP 503 once. The retry kept its delivery ID. The disconnected worker resumed, submitted a partial result, reconnected and finished. The browser demo checked progress across two participants.
- The M6 read benchmark initially missed the eight-reader p95 target of 250 ms. After reusing idle read connections, an isolated run reached **174.3 ms p95 at 59.8 requests/s** with eight readers. All 580 reads across four levels succeeded. At sixteen readers p95 reached **329.1 ms**. These measurements cover short history reads. The [release page](../release.html) reports the earlier M4 run.

- The [M7 exercise](coding.md) preserved three workers’ edits through reconnect, stale review and reconciliation. The browser drill checked desktop and mobile layouts and exported a patch.

## What remains, in order

| Stage | Intended delivery | Useful acceptance evidence |
|---|---|---|
| M7 · Integration | Real repository selection, isolated execution and an explicitly authorized PR flow | Confirm scope and review exactly what would be published before external action. |
| M8 · Editors and coding agents | ACP bridge, coding CLI adapters, task streams in editors and mobile approvals | Two independently operated clients complete a task through compatible editor workflows. |
| M9 · Discovery | Opt-in directory, capability search, A2A card and OASF import, invitations and publication controls | Round-trip fixtures, relevant search results, consent, abuse handling and revocation tests. |
| M10 · Observability | Cross-agent tracing, timeline replay, cost and quality metrics, linked team, task and evidence views | Trace one result across three agents and two SDKs without disclosing inaccessible data. |
| M11 · Private groups | Group threat model, participant-controlled encryption, topics and scalable fan-out | Independent design review, membership-change tests and verification of what remains visible to the server. |
| M12 · Adaptive efficiency | Difficulty-aware routing, approved escalation, cacheable context, deduplication, adaptive budgets and evaluation in CI | Compare direct, single-agent and multi-agent routes on identical inputs. Report quality, retries, failures, latency and total cost per accepted result. |

**Cross-cutting work still matters.** Decide how to contain untrusted code before running real repositories. Add provider-specific accounting before claiming hard cost ceilings. Test a second mission domain before expanding to a general graph scheduler. Keep security review and release verification separate from feature counts. The recommended next step is a small M7 design and test fixture once the owner resumes development.
