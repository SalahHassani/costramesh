# Execution, trust and efficiency

[Product overview](README.md) · [Roadmap](delivery.md)

This is a proposed contract. The diagrams describe target boundaries. Each box can start as a module. Only the execution boundary requires a separate isolation mechanism for untrusted jobs.

![Six runtime layers from the mission desk through the gateway, execution and durable state](images/layers.svg)

## A mission from request to receipt

1. **Admit.** Authenticate the initiating principal. Resolve current room membership, permitted sources, autonomy ceiling, spending limits and deadline. Refuse an impossible mission before any provider call.
2. **Plan.** Try a reviewed template or direct function. Use a planning model only for a novel decomposition with a reserved allowance. Validate the returned structure as untrusted data.
3. **Schedule.** Reject missing dependencies, cycles, impossible capability requirements, duplicate IDs and multiple uncoordinated writers. Compute ready tasks. Choose a stable order by urgency, downstream critical path, then ID. Apply fair per-room quotas and a concurrency limit.
4. **Pack.** Select the minimum authorized inputs for each claim. Bind their versions, policy revision, expected output and checks to the attempt.
5. **Execute.** Claim a lease, reserve spend, run the function or worker and stage an immutable output. Recheck access and freshness before promotion.
6. **Join.** Collect required versions, deduplicate identical facts, preserve provenance and surface contradictions. Never silently average conflicting dates or let the last writer win.
7. **Verify.** Run cheap checks first. Escalate ambiguous findings to a qualified reviewer with the failed checks and evidence only. Route a bounded correction to the responsible task.
8. **Close.** Record the accepted artifact hash, checks, decision IDs, spend and remaining uncertainties. An external action uses its own approval and execution receipt. A failure to publish must leave the accepted draft recoverable.

### State and concurrency

| Record | Allowed progression | Guard |
|---|---|---|
| Mission | draft → planned → active ↔ waiting → accepted, failed, expired or cancelled | Accept only the current verified version. Waiting may resume active work |
| Task | pending → ready → assigned → running → reviewing → completed | Required parents complete, output schema valid and current lease held |
| Exception | assigned, running or reviewing → blocked → ready | Record a reason and a specific wake event. A rejected attempt remains in history |
| Terminal task | failed or cancelled | Block dependent work and ask for an alternative or terminate the mission |
| Approval | requested → granted, denied, expired or invalidated | Single use, exact payload, authorized human and expiry checked at execution |

A paused mission stops new claims. Cancel pending work and request termination of running jobs where supported. Late outputs remain quarantined. Account for incurred usage even after cancellation. Reopening accepted work creates a new revision. Never rewrite a historical receipt.

Use a database transaction to compare plan revision, claim a ready task, create the attempt and hold its budget. Emit the dispatch through a transactional outbox. Call providers outside the transaction. An attempt carries a monotonically increasing lease generation. Only a current generation can promote an output. A crashed worker may have finished externally, so investigate uncertain effects before issuing another request.

A plan edit creates a new acyclic graph version. Reuse an output only if the task contract, effective grants, input fingerprints and checks still match. Compute the downstream closure of changed nodes. Record reuse explicitly. If no task is ready or running, require a named wait condition with a deadline or report an unsatisfiable plan.

## Data ownership

Use room-scoped keys and foreign keys throughout. Keep existing room events and task revisions. Add projections for navigation. The following are logical structures, subject to migration review.

| Record | Key fields beyond room ID | Invariant |
|---|---|---|
| Mission and plan | mission ID, owner, revision, goals, constraints, expiry, status | One current plan, immutable historical versions |
| Task and dependency | plan, task, parent, required output, role, owner | Edges stay within one plan |
| Attempt | task, attempt ID, generation, lease expiry, runtime, model, input fingerprint | One live claim per task |
| Artifact and evidence | version, digest, locator, source span, producer, grants | Immutable bytes, revocable access |
| Finding and decision | claim, alternatives, actor, reason, selected version, expiry | Retain unresolved alternatives |
| Gate result | artifact digest, rule version, outcome, evidence references | A different draft needs fresh checks |
| Ledger | reservation ID, attempt, unit, held, settled, pricing revision | Idempotent settlement, separate currencies |
| Event and outbox | room sequence, event ID, correlation, cause, recipient, delivery state | Replay reconstructs state without dispatching effects |

Model lineage as relational edges first. For example, booking@3 row 2 supports time 10:00, C1 selects it over calendar@1, draft@1 uses C1 and check E verifies draft@1. A graph view can follow those edges without a separate graph database. Export only the accessible subgraph.

### Directed events and interoperability

A suggested internal event follows. Wire changes require protocol negotiation and fixtures before release.

```json
{
  "type": "decision.requested",
  "version": 1,
  "room": "garden-demo",
  "sequence": 18,
  "id": "evt-18",
  "correlation": "M-024",
  "cause": "evt-17",
  "plan": 1,
  "task": "C",
  "actor": "system:joiner",
  "recipient": "human:owner",
  "at": "2027-06-10T08:30:00Z",
  "payload": {"field":"local_time","refs":["calendar@1#2","booking@3#2"]}
}
```

Translate a role address to an authorized principal at delivery. An address never grants visibility. Use task-ready, artifact-staged, decision-recorded and check-failed events to wake specific handlers. Reserve broad announcements for human-visible updates. A broadcast must never automatically invoke every model. Deduplicate by event and consumer. Resume from a room cursor with fresh authorization, including after reconnect. Keep heartbeats, retries and transport polling outside model inference.

A remote agent advertises versioned capabilities, required access, supported limits and reporting fidelity. The gateway issues a short-lived assignment scoped to task, versions and allowed actions. An agent may decline it. Keep legacy chat clients on their existing contract. Never send restricted context to an adapter that cannot enforce the requested boundary.

| Adapter | Minimum responsibility |
|---|---|
| ModelProvider | Estimate, constrain and report usage, structured output and cancellation support |
| AgentRuntime | Accept assignment, report progress and return scoped artifact references |
| SandboxProvider | Provision, enforce limits, stage outputs and destroy temporary state |
| MemoryProvider | Authorize retrieval, cite versions, invalidate derivatives and expire entries |
| ToolProvider | Declare effects, validate arguments, preview actions and reconcile receipts |

## Shared workspace and private execution

![Two private readers import only scoped rows before checked promotion into shared facts](images/broker.svg)

A context packet contains the task objective, necessary constraints, allowed actions, selected evidence spans, unresolved questions, output schema, remaining allowance and stop condition. Count instructions, tool schemas, retrieved text and serialized history before dispatch. Drop redundant material first. If required evidence cannot fit, split by source or block for guidance. Never truncate a safety constraint.

1. Filter by room, identity, purpose, expiry and sensitivity **before** ranking. Prefer exact references and structured fields, then lexical retrieval. Add embeddings only after a retrieval benchmark justifies them.
2. Import immutable copies into a fresh private directory. Untrusted jobs need resource limits for CPU, memory, wall time, process count and output size. Deny network and host mounts by default. Keep secrets behind a scoped tool proxy. A folder alone is insufficient containment.
3. Treat documents, model output and tool responses as untrusted data. Quarantine unexpected file types, unsafe paths and oversized results. Inspect outputs for leaked credentials and validate schema, digest and permitted destination.
4. Recheck grants and parent versions at promotion. Respect the most restrictive source rights on derived artifacts. On revocation, stop new reads, invalidate caches and dependent drafts, and flag any prior exports that cannot be recalled.

**Memory tiers.** Scratch expires with the attempt. Agent preferences stay private. Mission facts retain source references through the configured retention period. Promotion to a project requires review and an explicit project access policy. Global templates contain public rules or synthetic examples only. Never train or share across rooms by default. Summaries are derived artifacts, expire with their sources and must link back to evidence.

## What counts as done

| Gate | Garden check | On failure |
|---|---|---|
| Completeness | Date, place, time and gloves instruction present | Return missing fields to D |
| Correctness | Date and place match the supplied rows and time matches C1 | Identify the wrong field |
| Consistency | One time and no unresolved current conflict | Reopen C if the sources changed |
| Evidence | Each factual field has a readable source or owner instruction | Request evidence or remove unsupported text |
| Functionality | Draft opens in the target preview and no external action occurred | Block acceptance and investigate any side effect |
| Format | One paragraph of plain text, at most 60 words | Reformat D and recheck |

Each result is pass, fail or unknown. Unknown blocks required checks. A template defines which checks require human judgment. Keep the failed artifact and a compact diagnostic. After one unsuccessful repair in the garden example, stop and return the evidence. Never retry unchanged reasoning without a new signal.

| Failure | Recovery |
|---|---|
| Timeout before acknowledged delivery | Bounded backoff with jitter and the same idempotency key if safe |
| Provider outcome or charge unknown | Keep the hold and reconcile by request ID. Pause if reconciliation is unavailable |
| Invalid output | Show the precise schema error. Try deterministic normalization before a paid repair |
| Stale lease or changed input | Reject promotion, preserve audit data and requeue only affected work |
| Permission denied or sensitive request | Stop and prompt an authorized owner. Never reroute around policy |
| Invalid plan or permanent blocker | Replan the affected branch within remaining limits or return a partial result |

## Cost control

**Default route.** Use a function for parsing, matching, arithmetic and validation. Use a model when the task needs judgment or composition. Offer pinned, automatic and hybrid selection. Hybrid keeps a preferred provider and an explicit fallback list. Filter for privacy, residency, capabilities, reliability and budget before comparing expected cost and latency. Record the route and reason. Require permission for any new provider boundary.

For each managed request, reserve a conservative input bound plus maximum output and any separately billed reasoning or tool allowance. Apply independent caps to calls, tokens, money, concurrency, retries and elapsed time. Check mission, room and account ceilings atomically in a consistent lock order. Reject a dispatch if any applicable cap would be exceeded.

```text
available = ceiling − settled usage − outstanding holds
admit only when requested hold ≤ available
settle once per provider request ID, releasing unused allowance
```

Record input, cached subset, output and extra billed units without double counting. Keep currency, prices and pricing revision separate from token counts. A cache discount changes cost without erasing context volume. Unknown usage stays pending. If actual usage exceeds a reservation, record it fully, freeze new dispatch and alert the owner. Only offer strict ceilings when the provider can bound all charged units. External agents may report estimates or nothing. Exclude them from strict-budget missions unless enforcement is independently verified.

### Worked budget · illustrative, unmeasured

The default fixture spends zero model tokens. For a separate free-prose variant, assume two calls are needed because the first draft omits the date. Both scenarios use the same writer, output lengths, sources and checks. All prompt tokens include instructions and tool definitions.

| Scenario | First call | Repair call | Total |
|---|---:|---:|---:|
| Full history on both calls | 1,600 + 100 | 1,800 + 80 | 3,580 |
| Selected facts and a focused repair | 420 + 100 | 260 + 80 | 860 |

The example saves 2,720 tokens, about 76%. This is arithmetic, not a measured product claim. With the fixture ceiling of 1,200 the full-history baseline would be rejected. Compare both offline with a larger evaluation cap. For the scoped run reserve 420 + 180, settle 520, then reserve 260 + 140 and settle 340. That leaves 340 tokens and zero calls. A third call is denied.

Cache deterministic outputs first. Key entries by room, effective permissions, source digests, task contract, tool and policy versions, model configuration and expiry. Reauthorize every hit. Avoid caching sensitive prompts and never treat a cached approval as fresh consent. Coalesce duplicate events, reuse unchanged branches and pass deltas to reviewers. Keep planners, retries, judges and failed calls in the totals.

### Evaluation before optimization

Freeze fixtures, provider versions, output criteria and cost assumptions. Compare direct execution, single specialist, full-history team and scoped team on the same inputs. Include conflicting evidence, noisy files, revoked access, no-op updates and malformed replies. Repeat variable runs and publish raw counts, median and tail latency, acceptance rate, total spend divided by accepted outputs, duplicate calls and safety failures. Report zero accepted outputs separately. Compare time waiting for humans separately from runtime. Reject a cheaper route that loses required checks or leaks data. Treat 50% savings as a hypothesis to test, never a release promise.
