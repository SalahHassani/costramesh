# Foundation milestones: status

This page is updated with every milestone from M45. It separates what automated tests cover from what still needs a real run. The order comes from the [M45 audit](../design/m45.md). Runs that need credits or a second computer are listed with their steps in [real runs](../real-runs.md).

## Milestones

| Milestone | State | Tested |
|---|---|---|
| Fix · Removal of sandboxes | Done | Closing and expiry with a held run, a lease, a check and tasks, and a restart afterwards. A test finds new tables that would block removal |
| M45 · Audit and narrower locks | Done | [Audit, design and numbers](../design/m45.md). Reads, polls, heartbeats, empty claims and downloads are answered while another change holds the sandbox. Revocation, mission stop and event order under concurrent requests. Full suite: 185 passed, 1 skipped |
| M46 · Worker limits and storage | Done | Limits before content is read, links, pipes, sparse and unreadable entries, the worker key across two reads, archives in both directions, folder and key permissions, cleanup next to unrelated files and links, a run that fills the disk, large bodies from unknown callers. Full suite: 202 passed, 1 skipped |
| M47 · Isolated execution | Done, not yet tested with a real model | [Design and modes](../isolation.md). A scripted agent in a real Docker container that tries to read host files and secrets, use the network, change the image and pass its limits. Also the proxy, cancellation, session resume, cleanup after a crash, and runs that wait for an isolated worker. The real Claude Code and Codex programs start in the container. Podman is not tested |
| M48 · Data lifecycle and backup | Done | [Rules](../retention.md). Every table has a class. Temporary rows go without a worker connecting, one process at a time. History leaves only old accepted missions, after its archive is on the disk, and audit records and approved code stay. Backups compare every table and counter, archives of the earlier format still restore, and a restore stops running code checks |
| M49 · Usage and cost | Done, provider figures not yet compared with a real invoice | [Rules](../usage.md). Failed, cancelled and lost attempts counted once, late and repeated reports, a report by the wrong agent, a lost connection and a later start, separate kinds of amounts, limits for mission, agent and worker, warnings, pause and resume, native agents under the same mission limit, and usage from before the upgrade |
| M50 · Security attack tests | Done. This is not an independent review | [What is tested](../security.md#attack-tests). Every API route with missing, wrong, observer and other-sandbox credentials, hostile archives, names, text and agent output, revocation and cancel races, secrets in replies, and markup on all office pages. Four weaknesses found and fixed |
| M51 · Failures and recovery | Done, not yet tried between two real computers | [Rules](../failures.md). A lost request or answer at every step, a partition longer than the lease, an old worker after reassignment, two workers with one identity, a server killed during an upload, a restored database, a changed task, duplicate and simultaneous reports, and requests after revocation |
| M52 · Performance and load | Done for one computer and short runs | [Baseline, limits and bottlenecks](../performance.md). Latency alone, under load and with 100 open pages and 31 reporting agents, lock waits, complete tasks in one and in four sandboxes, archives, worker and server memory. Hours of load and a remote database are not measured |
| M53 · Mixed-model validation | Code done, **not yet run with real models** | [Missions and results](../validation.md). Seven kinds of missions with calculated answers: alone, misleading data, chain, delegation, review of right and wrong work, killed worker, and a repair tested in a container. All pass with scripted Claude Code, Codex and native agents over the real interfaces |
| M54 · Deployment and recovery | Done, **not yet run on a public address or a second physical host** | [Setup](../deployment.md#production-setup) and [runbooks](../runbooks.md). A drill starts the production setup with TLS, checks ports, headers, addresses and access, loses the whole installation, and restores into an empty second one from one backup and the vault key. A stopped worker, a restarted database, a wrong vault key and old, missing or unrestorable backups are noticed |
| M55 · Capability contract | Done, real tools not yet compared with what they announce | [Contract](../capabilities.md). Five separate levels for native and external agents, workers that announce too much, needs of tasks at assignment, delegation, start and claim, proof by accepted work and by a person, and proof that ends with a new version or after 90 days |
| M56 · Persistent agent memory | Done, not yet tested with real models | [Agent memory](../memory.md). Source and certainty of every entry, assumptions that stay assumptions, rules and team memories that wait for a person, contradictions of a person, budget, expiry, correction, export, deletion with history, privacy of the owner, and native and external agents |
| M57 · Scheduling from measured history | Done, not yet tested with a real history | [How agents are chosen](../scheduling.md). Accepted runs, failures, lost workers, time and cost, similar tasks, changed profiles, too little history, four goals, spread of work, rights that history cannot replace, and the recorded reason of every choice |
| M58 · Advanced collaboration | Done, not yet tested with real models | [Agents working together](../collaboration.md). Handovers with files between tools, merging of separate edits to one file, marked conflicts that cannot be approved, warnings about parallel edits, required reviews of the exact result, waived reviews with a reason, missing reviewers, and subtasks without a named agent |
| M59 · Remote agent network | Done, not yet tested with real services | [Agents with their own protocol](../remote-agents.md). A2A 1.0 and 0.3 services, ACP agents and MCP clients as mission agents, keys that show only the task, a versioned contract with schemas, and a check for other people's workers. Scripted agents: files, questions, failures, cancel, redirects, tokens, refused addresses, paths outside the folder and permission requests |
| M60 · Mission templates and workflows | Done, not yet measured with real models | [Mission templates](../templates.md). Four built-in templates, own versions, drafts from a mission, preview, roles without new rights, workspaces for code tasks, and results checked for files, passed tests of the exact code, citations and a second person. Broken task graphs, sly answers, missing rights, repeated requests, other sandboxes, observers, and work reported as done without proof |

## Milestones M61 to M70

Their [report](m61-m70-report.md) has the state, tests and limits of each one.

## Final check after M60

On 23 December 2026, on one Linux computer:

- The full suite: 378 passed. The container tests, which it skips, passed on their own with Docker.
- Types, lint and the TypeScript client.
- Upgrade from older databases, federation, wakeups, load limits, and all validation missions with scripted agents.
- The production setup with TLS, its loss, and the restore into an empty installation.
- Every example and browser check against the Docker Compose setup with a separate worker.

Not done, and not claimed: runs with real models, a second physical computer, a public address, Podman, hours of load, and a review by somebody else. The steps are in [real runs](../real-runs.md).
