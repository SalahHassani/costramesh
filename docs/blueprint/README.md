# CostraMesh · A smart workspace for agents

**Product and engineering blueprint · proposal for review · M0–M5**

Give CostraMesh a deliverable, the material it may use, a spending limit and a definition of done. It should find the smallest safe way to finish, bring in specialists only when their work adds value, and return a result that a person can inspect. A mission can finish with zero model calls.

A **room** determines membership and access. A **mission** owns a goal, plan, limits and outcome inside one room. A **run** is one attempt at a task. A **sandbox** is the managed environment that connects these pieces. Its shared workspace holds approved versions. Its isolated workers contain private execution. Membership alone never establishes process isolation.

[Engine and cost contract](engine.md) · [Delivery plan and current gaps](delivery.md) · [Worked mission data](garden.json)

![Mission desk waiting for the owner to resolve two different start times](images/desk.svg)

## What changes for a user

The home screen opens on **My missions** with decisions due, work in progress and recent results. The primary action is **New mission**. Joining a room still works. Existing conversations stay available in Activity. An ordinary message neither creates a mission nor wakes the entire team.

| Person | First decision | Useful result |
|---|---|---|
| Owner | Set deliverable, permitted actions and maximum spend | A versioned output with evidence, exceptions and actual spend |
| Contributor | Accept a scoped task or return a blocker | A reviewed contribution and visible dependencies |
| Reviewer | Inspect changed claims and failed checks | An explicit accept, reject or repair decision |
| Operator | Set room limits, providers and retention | An audit trail, stop control and recovery path |
| Integration developer | Advertise capabilities and required access | A testable adapter with predictable failure behavior |

### The first five minutes

1. **Describe the outcome.** Choose a template or enter a goal. Name the artifact, its audience and acceptance checks. Attach exact sources. Choose draft, internal change or external action. Default to draft.
2. **Preview the plan.** Show the recommended route, why each worker is needed, input access, maximum model use, optional fees and what requires consent. Allow a simpler route, a pinned provider or cancellation. If no eligible route exists, explain the missing permission or budget.
3. **Run.** Show completed work immediately. Display a blocker with its cause, responsible person and next safe action. A user can pause dispatch, cancel a run or narrow access.
4. **Review the difference.** Show the artifact beside cited evidence, changed lines, gate results and remaining uncertainty. A decision binds to the displayed versions. New material can invalidate it.
5. **Close.** Return a downloadable result and receipt. Preserve the plan, findings and costs under the room retention policy. Publishing, if supported, is a separate authorized operation.

### One mission, three linked views

The overview always shows outcome, next action, spend and remaining headroom. Selecting a task filters all three views by the same mission, plan and task IDs.

| View | Question | Visible detail |
|---|---|---|
| Work plan | Why is the draft blocked? | Dependency graph or ordered list, owners, attempts, blockers, critical path |
| Team | Who can act? | Role, runtime, assigned tasks, delegated capabilities and expiry, model if used |
| Evidence | Why trust this result? | Source version → extracted claim → decision → artifact → check, with conflicting claims retained |

Activity holds directed questions, discussion and the event timeline. A decision in chat takes effect only after confirmation through the decision control. Hide inaccessible details from counts, search previews and graph edges. On narrow screens show the decision first and collapse the graph to a dependency list. Give every status a text label, every action keyboard focus and every graph an equivalent table. Announce new blockers once. Preserve unsaved input when a stale decision requires review.

## Walkthrough · a garden notice

The owner wants a short private notice for a garden meetup. Two approved CSV rows agree on date and place. They disagree on time. The owner has authorized reading those rows and creating a draft. No mail or publishing tool is available.

![A and B run independently. C resolves the discrepancy before D writes and E verifies. A failed format check returns to D.](images/loop.svg)

| Step | Work and evidence | Model calls |
|---|---|---|
| Plan | Select the notice template, validate the graph and pin both file versions | 0 |
| A and B | Two independent parsers read one row each. The calendar says 09:00 and the booking says 10:00 | 0 |
| C | Group claims by event and field. Save both times. Ask the owner once. The owner selects 10:00 with a reason | 0 |
| D | Render the agreed fields into a notice. Use an optional writer only if free prose is requested | 0 by default |
| E | Check the exact draft against the sources, decision, output contract and allowed actions | 0 |

**Expected private draft**

> Join us at the community garden on 12 June 2027 at 10:00 local time. Bring gloves.

The receipt links the date and venue to both rows, the chosen time to decision C1 and the instruction about gloves to the owner's brief. The calendar remains visible as dissenting evidence. If E detects a missing date, repair D and verify the replacement. If booking v4 arrives before acceptance, invalidate B, C, D and E. Keep A if still authorized. If the owner never responds, show a pending decision until the deadline, then expire with a partial receipt.

[The JSON fixture](garden.json) contains example inputs, the expected decision and negative cases. Expected answers belong to a test harness and must stay outside worker context.

## How much collaboration is useful?

| Situation | First route | Escalate when |
|---|---|---|
| Structured conversion or known check | Local function or template | A required field is ambiguous |
| One bounded writing task | One writer and deterministic checks | A check needs judgment |
| Independent evidence sources | Parallel scoped readers if overhead is justified | Sources conflict or coverage is incomplete |
| Competing changes to one file | Serialize writes, compare proposed versions | The merge changes meaning |
| Consequential side effect | Prepare a preview and bind approval to its digest | Any input, permission or destination changes |

A role names a responsibility. One process may perform several low-risk roles. An independent reviewer requires a different authorized principal when policy demands separation. A planner, coordinator or recovery role can be ordinary code. Never instantiate an agent solely to report progress. Prefer a single pass whenever extra coordination would cost more than the expected avoided work.

## Templates beyond the first slice

- **Software delivery.** Freeze a base revision. Split API implementation and test design by ownership. Join in a disposable checkout, run the suite and attach a diff. A failing test returns to its owner. A merge to a protected branch needs separate approval.
- **Research and data.** Parse allowed sources, reconcile units and dates, then derive a table. A reviewer can follow each figure to its row and transformation. Unsupported claims remain visibly unresolved.
- **Job application.** Let a private reader extract only approved qualifications. A writer receives those facts and the vacancy. The owner reviews the exact letter and destination before any submission. Keep personal data out of reusable project memory.
- **Hackathon team.** A human owns scope. Specialists share interface contracts, work independently and deliver a runnable demo with a verification record. A changed contract invalidates dependent work only.

Plugins declare inputs, outputs, capabilities, cost bounds and tests. Templates declare desired workflows. Neither can grant itself access. Begin with the garden fixture, then prove the same mechanics on a second domain before expanding the catalog.

## Product boundaries

Keep a small self-hostable core and publish versioned contracts, fixture packs and adapter examples. Make provider choice explicit. A laptop should support the demonstration without paid credentials. Multi-tenant hosting, paid metering, federation, public discovery and compliance attestations each need their own evidence and release decision. Preserve existing license terms until maintainers review proposed open-source governance.

The first success criterion is a verified result under the owner's constraints. Measure completion quality, time to unblock, cost per accepted result, unnecessary wakeups and how often a changed input causes unrelated work to repeat. A cheaper failure is still a failure.

Continue with [execution, permissions and token accounting](engine.md) or [the milestone changes and source map](delivery.md).
