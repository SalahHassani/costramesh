# Foundation milestones: status

This page is updated with every milestone from M45. It separates what automated tests cover from what still needs a real run. The order comes from the [M45 audit](design/m45.md). Runs that need credits or a second computer are listed with their steps in [real runs](real-runs.md).

## Milestones

| Milestone | State | Tested |
|---|---|---|
| Fix · Removal of sandboxes | Done | Closing and expiry with a held run, a lease, a check and tasks, and a restart afterwards. A test finds new tables that would block removal |
| M45 · Audit and narrower locks | Done | [Audit, design and numbers](design/m45.md). Reads, polls, heartbeats, empty claims and downloads are answered while another change holds the sandbox. Revocation, mission stop and event order under concurrent requests. Full suite: 185 passed, 1 skipped |
| M46 · Worker limits and storage | Done | Limits before content is read, links, pipes, sparse and unreadable entries, the worker key across two reads, archives in both directions, folder and key permissions, cleanup next to unrelated files and links, a run that fills the disk, large bodies from unknown callers. Full suite: 202 passed, 1 skipped |
| M47 · Isolated execution | Done, not yet tested with a real model | [Design and modes](isolation.md). A scripted agent in a real Docker container that tries to read host files and secrets, use the network, change the image and pass its limits. Also the proxy, cancellation, session resume, cleanup after a crash, and runs that wait for an isolated worker. The real Claude Code and Codex programs start in the container. Podman is not tested |
| M48 · Data lifecycle and backup | Done | [Rules](retention.md). Every table has a class. Temporary rows go without a worker connecting, one process at a time. History leaves only old accepted missions, after its archive is on the disk, and audit records and approved code stay. Backups compare every table and counter, archives of the earlier format still restore, and a restore stops running code checks |
| M49 · Usage and cost | Done, provider figures not yet compared with a real invoice | [Rules](usage.md). Failed, cancelled and lost attempts counted once, late and repeated reports, a report by the wrong agent, a lost connection and a later start, separate kinds of amounts, limits for mission, agent and worker, warnings, pause and resume, native agents under the same mission limit, and usage from before the upgrade |
| M50 · Security attack tests | Done. This is not an independent review | [What is tested](security.md#attack-tests). Every API route with missing, wrong, observer and other-sandbox credentials, hostile archives, names, text and agent output, revocation and cancel races, secrets in replies, and markup on all office pages. Four weaknesses found and fixed |
