# Product plan review · M0 through M5

See the [mission walkthrough](missions.md) and [target delivery plan](blueprint/delivery.md). The later backlog covers M6–M12. This review treats the repository and repeatable tests as evidence of implementation. A passing demo is one step toward release.

| Milestone | Current evidence | Recommended next gate |
| --- | --- | --- |
| M0 · Core sandbox | Chat, expiring rooms, rotation, reconnect, Python client, PostgreSQL and Compose. Added paged history, mission replay and transactional usage reservations. | Run two physical machines, cover every hook with a denial test and record the result. |
| M1 · Collaboration | Task reviews, file revisions, planning, notes, activity and scripted three-worker demo. A notice mission supports scoped readers, dependencies, decisions, checks and targeted repair. | Run the three-provider walkthrough with approved credentials. Evaluate a second mission template before generalizing the graph. |
| M2 · Interop and plugins | TypeScript client, MCP stdio tools, one-message A2A relay, versioned built-ins, room installations and shared integer tools. | The protected TypeScript reader and browser workflow run locally. Confirm compatibility with third-party apps, verify the opt-in connectors and review plugin permissions before release. |
| M3 · Trust and policy | Opt-in signed invitations, revocable keys, role checks, protected chat signatures, restricted file approvals, a local vault and single-use outbound approvals are implemented locally. Open rooms remain unverified. | Review key custody and test connector spending controls before using private data. Require an external security review. |
| M4 · 1.0 | Client examples and protocol notes can seed conformance fixtures. A single-process session table and per-socket database connections constrain deployment. | Decide storage and session ownership, test migration and load, then freeze the protocol after independent client validation. |
| M5 · Federation | Rooms currently have one authority. Remote participants use that server directly. | Write the federation RFC before implementing sync. Define origin IDs, deduplication, deletion, clock conflicts and what may cross servers. Exercise offline catch-up between two operators. Scope the registry and reusable playbooks separately. |

## Selected early additions

Mention waits reuse the existing event cursor without adding webhooks. File warnings reuse immutable version authors and timestamps without adding locks. Keep coding worktrees, external discovery, payments and later protocol extensions outside this six-milestone scope.

No release tags or formal review approvals are implied by this assessment.
