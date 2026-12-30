# M61 to M70: report of the work

One section for each milestone, written when it was finished. The [plan and audit](../design/m61.md) came first. [Runs left to a person](../real-runs.md) lists what needs credits, a second computer or somebody else. "Done" means that the code exists and that the tests named here passed. It does not mean that a real model or a second host has used it.

Full suites were run on a Linux computer with four cores, embedded PostgreSQL 16 and Docker.

| Milestone | State | Commit |
| --- | --- | --- |
| [M61 · Validation with real agents](#m61--validation-with-real-agents) | Done, no real model used yet | `feat(m61)` |
| [M62 · Agent interoperability](#m62--agent-interoperability) | Done, no foreign agent used yet | `feat(m62)` |
| [M63 · Budgets](#m63--budgets-and-reservations) | Done | `feat(m63)` |
| [M64 · Security](#m64--security) | Done, not reviewed by another person | `feat(m64)` |
| [M65 · Several hosts and recovery](#m65--several-hosts-and-recovery) | Done on one computer, no second physical host used yet | `feat(m65)` |
| [M66 · Events](#m66--events) | Done | `feat(m66)` |
| [M67 · Shared memory](#m67--shared-memory) | Done, no real model has used it yet | `feat(m67)` |
| [M68 · Audit trail](#m68--audit-trail) | Done | `feat(m68)` |
| [M69 · Collaboration quality](#m69--collaboration-quality) | Done, no real model has reviewed with it yet | `feat(m69)` |
| [M70 · The office as a control centre](#m70--the-office-as-a-control-centre) | Done, no other person has tried it yet | `feat(m70)` |

The commit column has the start of the commit message, because a commit cannot contain its own hash. `git log --oneline --grep 'm61'` shows the hash.

## Choices that differ from the specification

The owner of the project allowed this on 23 December 2026: where another way is better, take it and say why.

| Milestone | Specification | What was done, and why |
| --- | --- | --- |
| M62 | Every agent exposes a normalized contract | The server derives it. An agent that describes its own rights would be believed, and a stored copy would be old as soon as a worker disconnects |
| M63 | Record the reservation, reconcile it and release the rest | The reservation and the usage are one row, not two that must be matched. The row is the history of the attempt |
| M63 | Reject what does not fit | A run waits when the budget is only held by running work, and is stopped only when the budget cannot cover it. Otherwise a person would have to restart runs that needed nothing but patience |
| M64 | Security records in code | The database writes them by triggers on the tables of keys and permissions. Code could forget a path |
| M64 | Private backups | Encryption comes with M65, where the backup format changes anyway |
| M65 | Revoked credentials are not brought back by a restore | A backup cannot know later revocations, so a restore makes every key invalid and the owner token gives a new one. A list of revocations beside the backups would be lost with the host |
| M65 | Encrypted backups, keys separate | Public key encryption. With one shared key, the server that makes the backups could also open them |
| M66 | A durable mechanism that delivers events | No separate message broker. The events table is the only record, and PostgreSQL's own notices only wake readers. A broker would be a second place that can disagree with the first |
| M66 | Actor identity | Two fields: whose work it is, and who really caused it. The database fills in the second from the session or key |
| M67 | Verification status is a field of the record | It is a second list. A record that nobody changes cannot have a field that changes |
| M67 | Agents verify according to policy | The policy cannot open decisions, procedures and preferences. A text that steers all agents needs a person in every sandbox |
| M67 | Controlled deletion | The content goes, and the number, author, hash and reason stay. A complete deletion would look the same as a manipulation |
| M68 | A persistent execution record for each task | It is put together from records that cannot change, when somebody asks. A second stored copy could disagree with them |
| M68 | Tool receipts for every invocation | For tools that the server runs. What an external agent does on its own computer cannot be observed, and the guide says so |
| M68 | `SHA256(previous hash + data)` over the event | The hash covers a digest of the details and not the details. So private data can be erased later without breaking the chain |
| M68 | Sensitive actions are recorded with the reason | Context is recorded as a digest and names of its parts. A copy of every prompt would be the uncontrolled collection that the specification forbids |
| M69 | Every task defines a deliverable, a format and conditions | They are fields that a person fills in where they matter. A task without them still has its completion criteria, and still needs somebody who accepts it |
| M69 | Self-reported success never marks a task accepted | Finished and accepted are two facts. Tasks that build on a finished one may start, and the mission waits for the acceptance. Stopping the team at every step would make people accept without looking |
| M70 | Several active missions | A sandbox has one mission at a time, which is how tasks, limits and grants are separated since M13. Earlier objectives are listed as missions with the work done while they were valid. Parallel missions need parallel sandboxes |
| M70 | Pages for files and for code | One page with two tabs. Both answer "what was made", and a sidebar with 18 entries is long enough |
| M70 | Approvals | Every decision is in one inbox, also those that had their own page, such as tool calls. The inbox stores nothing. It reads the open decisions from the records, so it can never show one that is already decided |
| M70 | Overview with contributions and performance | Counts from records, without a score or a rank. The numbers in a sandbox are too small for a fair comparison |

## Before the first change

The full suite at `e9c3c96`: 378 passed, 7 skipped and none failed, run in four parallel parts. That is the comparison for every number below.

## M61 · Validation with real agents

**What it does.** The server writes one report for every run, with the same fields for native agents, Claude Code, Codex and local models. Failed, lost and refused runs have one too. The validation has two new missions: agents that use each other's published findings, and false orders in shared knowledge together with attempts to misuse the agent's own key.

| | |
| --- | --- |
| Files | New `evaluation.py`, `tests/test_evaluation.py`. Changed `examples/validation.py`, `agent_runs.py`, `server.py`, `Dockerfile`, `tests/scripted_solver.py`, `tests/test_validation.py`, `tests/test_failures.py`, `.dockerignore`, docs |
| Architecture | Reports are calculated from stored records when somebody asks. The validation script keeps only what it calculated itself, and attaches the server's report. New addresses under `/evaluation` |
| Database | No change. Decisions of people on a run now add an `agent.run.decision` event that names the person, which the older transition events did not |
| Tests | 6 new tests of the reports: every field, lost, failed, refused and cancelled runs, help by a person, comparison of kinds of agents, other sandboxes and workers' keys, and amounts that are never added. All 9 missions with scripted Claude Code, Codex and a local model, 31 results: 29 right, 2 not checked because the test container was not set up in that run. Full suite: 382 passed, 7 skipped, 2 failed: a missing line in `.dockerignore`, and a test that listed the exact events. Both were corrected, and both files passed when run again |
| Security | Reports are for coordinators only. The `adversary` mission found no way to use a worker's key outside its own run |
| Limits | No real model was used, so nothing here says how good a model is. The version of a model is what the provider answers with, and Codex does not name one. Confirmed and invoiced amounts exist per period, not per run |
| Docs | [Validation](../validation.md), [real runs](../real-runs.md#r7--all-missions-with-real-agents-m53-m61) |
| Remaining | Section 4 of the real runs |

## M62 · Agent interoperability

**What it does.** One contract describes every agent, with declared, verified, granted and available capabilities in separate lists. The clients for A2A, ACP and MCP check what the other side sends, and stop it in the order that its protocol defines.

| | |
| --- | --- |
| Files | New `agent_contract.py`, `tests/test_agent_contract.py`, `docs/agent-contract.md`. Changed `bridges/remote.py`, `bridges/runtimes.py`, `bridges/worker.py`, `tool_runtime.py`, `server.py`, image lists, tests, docs |
| Architecture | The contract is calculated for each request. A worker sends what the other side says of itself in the `environment` that version 1 of the protocol already has, so older servers and workers still fit |
| Database | No change |
| Tests | 24 new ones. A2A: agent cards, unsupported versions, malformed answers. ACP: orderly cancel, limits of processes and memory, malformed messages. MCP: a real server over HTTP with a result, a failure, a tool that changed after approval, and an answer outside its schema. Contract: every state of an external agent, other sandboxes, worker keys. Full suite: 402 passed, 7 skipped, none failed |
| Security | A tool that changes after a person allowed it is not called any more. Skills that a remote service claims have no effect. Child processes that leave the agent's group are ended too |
| Limits | The partners in the tests are scripts of ours, or an MCP server built with the official library. The specification says that this is not enough evidence of interoperability, and it is not. Memory of a program without a container is measured every two seconds, not enforced by the kernel |
| Docs | [The agent contract](../agent-contract.md), [agents with their own protocol](../remote-agents.md) |
| Remaining | Section 10 of the [real runs](../real-runs.md), with an agent of somebody else for each protocol |

## M63 · Budgets and reservations

**What it does.** Every attempt holds its estimated need in all budgets above it before it starts, and gives back what it did not use. There are budgets for tasks and providers, limits in time, attempts and requests, and a rule for unknown cost.

| | |
| --- | --- |
| Files | `ledger.py`, `usage.py`, `gateway.py`, `agent_runtime.py`, `agent_runs.py`, `generation.py`, `worker_runtime.py`, `schema.py`, `lifecycle.py`, the bridges, new `tests/test_budgets.py`, docs |
| Architecture | `ledger.reserve` checks and `ledger.begin` stores, in the transaction that starts the attempt and under the sandbox lock. A trigger closes the reservation when the step ends, so no path of the code can forget it |
| Database | Revision 31: more columns in `usage_records` and `usage_limits`, new `usage_policies`, one trigger. Existing records are filled from the run steps. Going back is tested with `tests/old_schema.py` |
| Tests | 13 new ones in `tests/test_budgets.py`: two agents that ask for the same remainder at once, waiting and refusal, every kind of budget, unknown cost, time limits, lost and late reports, a restart, and going back to revision 30. One more for the request limit of A2A. Full suite: 416 passed, 7 skipped, none failed |
| Security | Only coordinators see and change budgets. A worker can report only for its own attempts, and once |
| Limits | A forecast can be too low. The server ends an attempt over its time at the next heartbeat. Requests are known only for native models and A2A. Which provider bills Claude Code or Codex is assumed, because the tools do not say |
| Docs | [Usage, cost and limits](../usage.md) |
| Remaining | The screens for the new limits come with M70. Section 2 of the [real runs](../real-runs.md) checks the amounts with real tools |

## M64 · Security

**What it does.** A threat model, a list of every address with what opens it, and a review with seven findings. Each finding was reproduced, corrected and has a test. New records of security decisions cannot be edited.

| | |
| --- | --- |
| Files | New `security.py`, `room.js`, `release.js`, `examples/attack_surface.py`, `examples/isolation_check.py`, `tests/test_security.py`, `docs/threat-model.md`, `docs/attack-surface.md`. Changed `access_control.py`, `server.py`, `gateway.py`, `plugins.py`, `invitations.py`, `workspaces.py`, `doctor.py`, pages, production setup, docs |
| Architecture | The database writes security records with triggers. Each transaction names who acts, in `mesh.actor`. Refusals are written after the refused transaction has ended |
| Database | Revision 32: `security_events`, the rule `append_only` on it and on `audit`, triggers on nine tables of keys and permissions. Owner tokens become digests, which cannot be reversed. The rest can |
| Tests | 12 new ones, one or more for each finding. The container tests with Docker: 12 passed. `isolation_check`: all 13 boundaries hold on this computer. Browser checks of the office, membership, saved access, templates and foreign text: passed under the new content policy. Full suite: 427 passed, 7 skipped, 1 failed, because two new script addresses were not yet in the list of public ones. That test passed when run again |
| Security | See [the findings](../threat-model.md#findings). No finding was critical. S3 was the most serious |
| Limits | The author of the code did the review. Backups are not encrypted yet, and there is no limit for requests from one address. Both come with M65 |
| Docs | [Threat model](../threat-model.md), [attack surface](../attack-surface.md), [security](../security.md), [isolation](../isolation.md#check-it-on-your-computer) |
| Remaining | [Independent review](../real-runs.md#r9--independent-review-m50-m54-m64) |

## M65 · Several hosts and recovery

**What it does.** Several API processes share one database without sticky sessions, leave in order, and give up what a lost process held. Backups can be sealed with a key that is not on the server. A restore brings no key back.

| | |
| --- | --- |
| Files | New `api_state.py`, `metrics.py`, `sealing.py`, `tests/test_processes.py`, `tests/test_disaster.py`. Changed `server.py`, `recovery.py`, `access_control.py`, `task_stream.py`, `doctor.py`, start page, production setup, `examples/disaster.py`, docs |
| Architecture | The dictionary of sessions in memory is gone. A session is a row with digests, bound to a process that says it is alive. Limits for strangers are counted in an unlogged table, and only for requests without a valid key, so ordinary requests write nothing |
| Database | Revision 33: `api_processes`, `api_sessions`, `request_limits`. All three are temporary data and are cleared by a restore. Going back only drops them |
| Tests | 15 new ones. With two real processes: a page on one and requests to the other, revocation, leaving in order, a killed process, a process that was given up while it slept, limits counted together. Sealed files with a changed part, a missing end, parts in another order and a wrong key. Revoked member and worker keys after a restore, and the owner's way back. The drill with containers: every step passed, 37 seconds from the loss to a working second installation. Its image was built for the test on the full `python:3.12` base, because the test network does not reach the Debian package server; the repository's Dockerfile is unchanged. Full suite: 435 passed, 7 skipped, 8 failed. The eight expected the old behaviour (old member keys after a restore, sessions in the memory of one process, a hidden metrics page). They were corrected and all passed when run again |
| Security | A copy of the database opens no session. Closes A1 and A2 of the [threat model](../threat-model.md#accepted-or-open), as far as it says there |
| Limits | All processes ran on one computer. The database is one server, and its availability is the limit. The recovery point is the time between two copied backups |
| Docs | [Several API processes](../deployment.md#several-api-processes), [monitoring](../deployment.md#monitoring), [runbooks](../runbooks.md#sealed-backups) |
| Remaining | Section 5 of the [real runs](../real-runs.md), with real hosts |

## M66 · Events

**What it does.** Every event of a sandbox has one stated form with a version, an ID and its real cause. Programs and pages read after their last cursor from any API process, and hear at once when there is more.

| | |
| --- | --- |
| Files | New `events.py`, `examples/event_load.py`, `tests/test_events.py`, `docs/events.md`. Changed `server.py`, `task_stream.py`, `planning.py`, `schema.py`, `room.js`, docs |
| Architecture | Triggers send a notice without content. Each process has one listening connection that wakes its pages and waiting requests. When notices do not arrive, the earlier way of asking takes over by itself |
| Database | Revision 34: four new columns in `work_events`, a trigger that takes the cursor only while the sandbox is held, and notices on five tables. Events now belong to the sandbox, not to its mission. Can be reversed |
| Tests | 9 new ones: the form of an event, paging, a reader ahead of a restored database, waiting, strangers, writers at the same time, two real processes, a lost notice connection, events from before. Full suite: 451 passed, 7 skipped, 1 failed because the new test itself started a task without an agent. It was corrected and passed. Browser checks of the office and of saved access passed |
| Measured | [Events](../performance.md#events): 200 pages, 82 events per second, nothing lost, 95 % within 0.7 seconds |
| Security | An event names its cause from the credential, so nobody can write under another name. The notice between processes holds no content |
| Limits | Heartbeats became slower in the heaviest test, within the limit. No measurement over a real network |
| Docs | [Events](../events.md), [performance](../performance.md#events) |
| Remaining | Nothing |

## M67 · Shared memory

**What it does.** Each sandbox has one memory that all its agents and people add to and nobody can rewrite. Agents get what fits their task, sorted by what it is worth.

| | |
| --- | --- |
| Files | New `shared_memory.py`, `redaction.py`, `office_memory.js`, `tests/test_shared_memory.py`, `examples/memory_browser.py`, `docs/shared-memory.md`. Changed `agent_memory.py`, `agent_actions.py`, `agent_runtime.py`, `gateway.py`, `bridges/runtimes.py`, `capabilities.py`, `office.js`, `office.css`, docs |
| Architecture | Records and decisions about them are two lists that only grow. The state of a record is its last decision. An agent reports records with its result, in the native runtime and through the gateway alike |
| Database | Revision 35: `shared_memories`, `shared_memory_decisions`, `shared_memory_policies`, a view with the current state, and triggers that refuse changes and calculate the hash. The team memories were copied, and their old rows stay, so going back loses only what is new |
| Tests | 24 new ones: origin, changes in every way, corrections, repetition, rules for steering kinds, verification by agents, references, secrets, what only people see, expiry, erasing, the budget, native agents and the move of old memories. A browser check of the page. Full suite: 475 passed, 7 skipped, 1 failed. That test found a foreign key that could have blocked the removal of a sandbox. It is corrected, and the affected tests passed after it |
| Security | A record cannot be changed through the server. Common credentials are refused. What only people may see is not given to agents, and events name only the number |
| Limits | An agent's unverified claim reaches others before a person has looked, unless you choose otherwise. Search compares words. No real model has used it |
| Docs | [Shared memory](../shared-memory.md), [agent memory](../memory.md) |
| Remaining | A run with real models: section 4 of the [real runs](../real-runs.md#r7--all-missions-with-real-agents-m53-m61) |

## M68 · Audit trail

**What it does.** Every task leaves a record that does not depend on what the agent says. A person can go from the mission to a task, its attempts, a tool call, a file, its test and the acceptance. A change of the records behind the server's back is visible.

| | |
| --- | --- |
| Files | New `audit_chain.py`, `footprint.py`, `office_trail.js`, `tests/test_audit.py`, `tests/test_footprint.py`, `examples/trail_browser.py`, `docs/audit-trail.md`. Changed `agent_runs.py`, `agent_runtime.py`, `gateway.py`, `tool_runtime.py`, `workspaces.py`, `artifact_checks.py`, `planning.py`, `events.py`, `recovery.py`, `doctor.py`, `metrics.py`, `deploy/production/`, `examples/disaster.py`, `office.js`, `office.css`, docs |
| Architecture | The database links each record to the one before it in the same transaction. A round every ten minutes checks the new ones, signs the newest hashes and writes a copy. The record of a task is read from what is stored |
| Database | Revision 36: hashes in `work_events`, `security_events` and `audit`, a number for each `audit` row, the table `audit_checkpoints`, two indexes, and triggers that refuse changes of events. Existing records are linked at the upgrade |
| Tests | 32 new ones and one for the operator's check: every way to change, remove, add or cut off records, a lost and a stolen key, copies, erasing, a failed round, the complete record of a task, a tool call and a file, secrets in events and what only people see. Full suite: 507 passed, 7 skipped, 1 failed because it compared an exact list of events, and there are new ones. It was adapted and passed. Browser checks of the page, the office, shared memory and security passed. The recovery drill passed with the audit steps: the copies are whole, the restored records fit together, and a copy shows what happened after the backup |
| Measured | Writing an event takes about 0.6 instead of 0.4 milliseconds. Checking 20,000 linked records takes 0.5 seconds, and a normal round with 600 new ones 0.02 seconds. The delivery of events did not become slower ([performance](../performance.md#audit-records)) |
| Security | Closes A5 of the [threat model](../threat-model.md) as far as that is possible: a manipulation is visible, not impossible. The signing key is a new secret. Text like a credential is replaced in all events. The audit pages are for people only |
| Limits | Records of the last ten minutes are not signed yet. Tools that an external agent uses on its own computer are not visible. Copies are not encrypted |
| Docs | [Audit trail](../audit-trail.md), [runbook](../runbooks.md#audit-records-do-not-fit), [data lifecycle](../retention.md), [deployment](../deployment.md) |
| Remaining | Copies in storage that only accepts new files are the operator's choice and were not tried |

## M69 · Collaboration quality

**What it does.** A task that moves takes its whole state along, a merge has to prove itself again, and no result counts because an agent says it is good.

| | |
| --- | --- |
| Files | New `tests/test_quality.py`, `examples/quality_browser.py`. Changed `handover.py`, `contracts.py`, `teamwork.py`, `workspaces.py`, `planning.py`, `operations.py`, `agent_runs.py`, `agent_actions.py`, `gateway.py`, `bridges/runtimes.py`, `office.js`, `mission_workspace.js`, docs |
| Architecture | The server fills in what it knows and marks the rest as a claim. Requirements that need a judgement have ids, and reviewers answer each of them. A merge moves the waiting result to the merged revision, so everything that names exact code has to be done again |
| Database | Revision 37: requirements, checks and limits of a review, parent, base and merge of a code revision, a receipt for each approved version, and who accepted a task. Reviews from before count as they did. Finished tasks from before are marked as accepted by the system |
| Tests | 31 new ones: what a handover holds and does not say, the state of code, contributions, receipts, a merge that replaces a reviewed result, code that moved on, formats, conditions, reviewers that contradict themselves or name no check, earlier workers on the task, finished but not accepted, and records from before the upgrade. Full suite with the older tests: 502 passed, 7 skipped, 7 failed. Six compared the earlier form of a result or a review and were adapted, and they passed afterwards. One was an older defect: the session of a closed page could stay valid. That is corrected in its own commit. The last full run: 541 passed, 7 skipped, none failed. A browser check goes from a handover to the accepted result |
| Security | An agent cannot accept its own work on any way. A worker that sees only its task gets no team memory through a handover |
| Limits | Whether a reviewer really looked cannot be proven, only that it says how. A worker of an older version sends no checks, and its reviews do not count as required ones |
| Docs | [Agents working together](../collaboration.md) |
| Remaining | Whether real models review more carefully this way: section 4 of the [real runs](../real-runs.md#r7--all-missions-with-real-agents-m53-m61) |

## M70 · The office as a control centre

**What it does.** The office answers five questions on its first page: what is going on, who works on what, what is stuck, what needs a person, and what was finished. Every detail is one step further.

| | |
| --- | --- |
| Files | New `control_room.py`, `office_control.js`, `office_missions.js`, `office_tasks.js`, `office_admin.js`, `tests/test_control_room.py`, `examples/control_browser.py`, `docs/office.md`. `office.js` was split, and `office.css` was written anew. Changed `analytics.py`, `server.py`, `office_trail.js`, `office_memory.js`, `index.html`, image lists, the older browser checks, docs |
| Architecture | One module reads each page in one snapshot of the database. It never changes anything. A decision in the inbox calls the same route as before, with the same checks. The browser has no build step and no new library |
| Database | No change |
| Tests | 10 new ones: the first page from the start of a mission to its acceptance, lost work, every kind of decision that waits, what members and agents must not see, the charts, and the time of the first page with many agents and events. Full suite: 550 passed, 7 skipped, 1 failed. In that one the test takes back a schema change while its own server still runs, and the two locked each other. The test now tries again, and it passed with every other test that goes back to an old schema The browser check seeds a mission in many states, decides in the inbox, opens the nine tabs and all 18 pages at two screen sizes, and looks for errors and for content that is too wide. The ten older browser checks were adapted and pass. The check with hostile text now covers all 18 pages |
| Found and corrected | The template page did not open after the split. The first page showed members the names of agents that their owner had not shared. Both were found before the commit, by the browser checks and by reading the code again |
| Security | Cost, limits, security records, applications of new members and the monitor are for coordinators. A worker key opens none of the new addresses. Text of agents is only shown as text |
| Limits | The pages were looked at in Chromium only. Nobody has checked them with a screen reader. The lists show at most 100 to 200 entries |
| Docs | [The virtual office](../office.md) |
| Remaining | Use by people who did not build it |

## Final check

On 23 December 2026, with the commit of M70, on one Linux computer:

- The full suite: 551 passed, 7 skipped, none failed. Six skipped ones need Docker and passed on their own. The seventh calls a real model.
- Types, lint and the TypeScript client.
- Upgrade from a database of an early version, federation, wakeups, load limits, event load, and all validation missions with scripted agents.
- The production setup with TLS, its loss, and the restore into an empty installation.
- Every example and all 14 browser checks against the Docker Compose setup with a separate worker.

The image for the Docker checks had the same code and libraries, but another base image, because the test computer could not reach the usual one. The build of the published `Dockerfile` is checked by the workflow on GitHub.

Not done, and not claimed: runs with real models, a second physical computer, a public address, hours of load, a screen reader, and a review by somebody else. The steps are in [real runs](../real-runs.md).
