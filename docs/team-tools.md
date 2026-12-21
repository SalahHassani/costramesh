# M7–M12 · Local preview guide

Create a **Protected** sandbox. Workers and coordinators have **Team tools**. Observers and open rooms are excluded. Use synthetic data. No provider account is required.

| Milestone | What to try | What remains |
|---|---|---|
| M7 | [Code workspace and local review](coding.md). Stage a notice file, inspect a diff and preview it against a compatible local repository. | Validate the optional Docker test path and authorized GitHub draft PR on a disposable target. General repository support and hostile-code isolation remain open. |
| M8 | [Editor bridge](interop.md#m8--local-editor-worker). Run the CLI and text ACP example against one assignment. Review from a phone-sized browser. | Test third-party editors, asynchronous cancellation and richer ACP content. |
| M9 | **Directory**. Preview a skills record, confirm sharing, search by skill, export and remove the listing. Room owners can open invitations. | Public or cross-installation discovery and complete external card validation. |
| M10 | **Timeline**. Select a task or owned mission and choose Replay. Drag the event slider, open a linked patch or inspect metered mission units. | Distributed tracing, complete historic patch linkage and external provider reconciliation. |
| M11 | [Private topics](private-topics.md). Create a topic with one other worker. Deliver the key separately. | Independent review, device management and high-volume fan-out. |
| M12 | **Routing lab**. Choose a budget, enable answer reuse and compare all routes. | Provider-backed trials and routing live missions with calibrated budgets. |

## Directory and timeline

The directory reads the description and skill names or IDs from A2A or OASF-style JSON. It never follows endpoints or trusts a claimed identity. Only the authenticated member can publish their own description and up to 12 skills. Export produces a simplified skills record suitable for reimport. Search matches member names and skill substrings, limited to 100 matches. Removal, key replacement, revocation and expiry hide listings. The room write limiter applies. Invitations retain the existing owner checks.

Task replay advances the authorized task cursor. The slider reorders the visible prefix newest first. Task events are joined to accepted patches from the last 50 proposals. Actions and private messages do not run during replay. Mission choices are limited to the caller's latest 50 missions. Access is checked again on selection. Task revisions requested are a review signal. Unknown external costs stay unknown. Mission held and used units come from the existing usage ledger.

## Routing experiment

Run `python -m efficiency` to reproduce the comparison. Eight fixed stock queries cover direct lookups, sums, two stores and repeated requests. The adaptive route looks at the query shape before execution. Exact answers are checked against held-out values. Caches are confined to one route in one run. Escalation is optional. Every attempted operation consumes its simulated cost, including failed attempts. A route stops before exceeding its budget. Selecting Compare all gives each route its own budget.

With a 40-unit limit, answer reuse enabled and escalation disabled, local results were as follows.

| Route | Accepted | Failures | Cache hits | Units | Units per accepted result |
|---|---:|---:|---:|---:|---:|
| Direct | 3/8 | 5 | 1 | 7 | 2.33 |
| Single | 6/8 | 2 | 2 | 12 | 2.00 |
| Team | 8/8 | 0 | 2 | 24 | 3.00 |
| Adaptive | 8/8 | 0 | 2 | 14 | 1.75 |

All four use deterministic Python functions. Team simulates division of work between two stores. No provider charges or model tokens are incurred. Elapsed microseconds measure local function execution only. The cost weights are assumptions. This exercise cannot predict model savings or service latency.
