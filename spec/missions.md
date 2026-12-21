# Notice missions · HTTP extension v1

The existing [0.1 handshake](v0.1.md) is unchanged. Use the live socket's Authorization header on every HTTP request. All writes serialize with the room lock. Protected management requires a human coordinator. Owner reads are scoped by room and initiating name. Open-room names remain unverified.

| Method and path | Contract |
|---|---|
| GET /missions/capabilities | Supported version, template, operations, strict routes and eligible agent names. Eligibility describes assignment permissions, not online presence |
| POST /missions | Create with a unique key or return the current projection for the identical request. A changed request using that key conflicts |
| GET /missions | Last 50 mission IDs and deadlines for this initiator |
| GET /missions/{id} | Rebuild current state, usage and ordered event metadata. Refresh authorization on every read |
| POST /missions/{id} | Supply the current revision and one action. Reject stale or terminal changes |
| GET /reader/jobs | Current directed offers and running jobs visible to this protected agent |
| POST /reader/jobs/{id} | Accept, decline or return an exact typed row. No generic tool execution |

Minimal local request body

```json
{"key":"notice-001","instruction":"Bring gloves.","limit":1200,"minutes":60}
```

Omit sources for built-in records or supply two distinct file IDs as a sources array. The server pins their latest versions. Limit accepts 0–100000 tokens and minutes accepts 1–1440, capped by room expiry. Optional reader is the protected agent name. Delegation requires explicit strict=false. Optional fallback=true permits local extraction on decline. Reader packets always request zero model tokens.

| Action | Preconditions and effects |
|---|---|
| choose | Waiting for a conflict decision. Include selected A or B and nonempty reason |
| verify | Review state. Optional draft overrides the staged text for checking. Any mismatch fails the exact rendering rule |
| repair | Repair state. Rerender D and recheck E once |
| refresh | A newer version exists. Recompute affected work locally |
| pause / resume | Suspend or restore nonterminal work. Stale worker revisions cannot promote a result |
| local | Finish an assigned, running or declined B locally and retire the job |
| cancel | Stop a nonterminal mission. Return only ID, status and revision |

Reader replies require version 1, revision and action. Accept returns csv, ref, id, revision, version, task, deadline and model_tokens. A reconnect can accept the current running revision. Return must include fact with exactly date, place and local_time matching B. The server parses B independently before committing. Decline relinquishes the job. Closed assignments disappear. Retrying a completed return cannot duplicate its contribution. Owner and worker grants, current files and mission deadline are checked before accepting work.

Events use a contiguous per-mission revision independent of chat cursors. Replaying ordered patches never dispatches a job or executes a plugin. The response includes the current plan, immutable source references, selected facts, check results, SHA-256 digest of UTF-8 draft bytes and event metadata. Expiry and staleness are evaluated on read. A digest identifies content and is not an identity signature. Mission data is deleted with the room. Prior downloads are beyond server control.

The internal meter locks the mission, holds an upper bound per request ID and settles actual use once. Duplicate identical settlements leave state unchanged. A mismatch conflicts. Overruns freeze new reservations. Outstanding holds remain charged against availability. The notice path uses deterministic functions and creates no provider reservations. External effects use [separate approval routes](../docs/protected-rooms.md).

Errors include 401 for a missing live identity, 403 for denied access, 404 for inaccessible IDs, 409 for conflicting revisions or decisions, 422 for malformed input and 429 for room write limits. FastAPI may also return 422 for missing required headers.
