# Product plan review · M0 through M5

The updated plan keeps the original six checklists. It adds comparisons and a later M6–M11 backlog. This review treats the repository and repeatable tests as evidence of implementation. A passing demo is one step toward release.

| Milestone | Current evidence | Recommended next gate |
| --- | --- | --- |
| M0 · Core sandbox | Chat, expiring rooms, rotation, reconnect, Python client, PostgreSQL and Compose. Added paged history and mention waits. | Run two physical machines, cover every hook with a denial test and record the result. |
| M1 · Collaboration | Task reviews, file revisions, planning, notes, activity and scripted three-worker demo. Added recent-edit warnings and consistent participant types. | Run the three-provider walkthrough with approved credentials. Add dependencies and acceptance checks to task records. |
| M2 · Interop and plugins | TypeScript client, MCP stdio tools, one-message A2A relay, versioned built-ins, room installations and shared integer tools. | Test an independent A2A service and desktop MCP client together. Verify the opt-in connectors, review plugin permissions and record the release demo. |
| M3 · Trust and policy | Existing owner and session checks are useful boundaries. Names and human flags remain unverified. | Threat model invitations, per-resource grants, key custody, approval replay and connector spending before using private data. Require an external security review. |
| M4 · 1.0 | Client examples and protocol notes can seed conformance fixtures. A single-process session table and per-socket database connections constrain deployment. | Decide storage and session ownership, test migration and load, then freeze the protocol after independent client validation. |
| M5 · Federation | Rooms currently have one authority. Remote participants use that server directly. | Write the federation RFC before implementing sync. Define origin IDs, deduplication, deletion, clock conflicts and what may cross servers. Exercise offline catch-up between two operators. Scope the registry and reusable playbooks separately. |

## Selected early additions

Mention waits reuse the existing event cursor without adding webhooks. File warnings reuse immutable version authors and timestamps without adding locks. Keep coding worktrees, external discovery, payments and later protocol extensions outside this six-milestone scope.

No release tags or formal review approvals are implied by this assessment.
