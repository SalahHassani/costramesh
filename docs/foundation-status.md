# Foundation milestones: status

This page is updated with every milestone from M45. It separates what automated tests cover from what still needs a real run. The order comes from the [M45 audit](design/m45.md).

## Milestones

| Milestone | State | Tested |
|---|---|---|
| Fix · Removal of sandboxes | Done | Closing and expiry with a held run, a lease, a check and tasks, and a restart afterwards. A test finds new tables that would block removal |
| M45 · Audit and narrower locks | Done | [Audit, design and numbers](design/m45.md). Reads, polls, heartbeats, empty claims and downloads are answered while another change holds the sandbox. Revocation, mission stop and event order under concurrent requests. Full suite: 183 passed, 1 skipped |
| M46 · Worker limits and storage | Done | Limits before content is read, links, pipes, sparse and unreadable entries, the worker key across two reads, archives in both directions, folder and key permissions, cleanup next to unrelated files and links, a run that fills the disk, large bodies from unknown callers. Full suite: 202 passed, 1 skipped |
