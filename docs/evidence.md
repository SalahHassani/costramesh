# Evidence register

What is claimed, and what shows it. A capability with no row here has not been checked for this release. Kinds of evidence: **test** (automated, scripted agents and fixtures, no model), **browser** (a scripted browser run), **local model**, **real provider**, **people**. Runs that need credits, people or devices are in [real runs](real-runs.md), and none of them is counted here until it has a record.

| Claim (v0.2.0) | Evidence | Kind | Not shown |
|---|---|---|---|
| M109: one inbox for decisions, with history; a repeated external request waits once; of two decisions at once on a new member one counts; an accepted board result is in the history; a member who is not a coordinator cannot decide an external request | `tests/test_review_inbox.py`, `tests/test_control_room.py`, `tests/test_review_fixes.py` | test | Two decisions at once on the other kinds; use by a person; a real passkey device |
| M110: limits are enforced and what is cut is said; a missing token count keeps the answer and stays unknown; wrong settings are refused | `tests/test_context_limits.py`, `tests/test_reliable_calls.py`, `tests/test_review_fixes.py` | test, with fixed provider replies | Real providers; whether shortened tasks give as good answers; the bytes-per-token figure for non-Latin text |
| M111: five setup steps; Check setup tells a wrong setting from something not running; a missing or unreadable key has a recovery; no key value in the answer | `tests/test_onboarding.py`, `tests/test_review_fixes.py` | test, with fixed refusals | A new user finding their way (pilot, M117) |
| M112: one stage for each state; a board task moves into the mission once; a board result waits in the inbox | `tests/test_one_task_system.py`, `tests/test_control_room.py`, `tests/test_planning.py`, `tests/test_review_fixes.py` | test | Whether people understand the words (pilot, M117) |
| M109 and M111 screens load without script errors from a fresh copy started with `./costra start` | scripted browser walk, 2027-01-01, Linux container | browser | Other browsers, phones, macOS, Windows |
| M113: accepting does not publish; one decision per commit; a failed publication is not shown as done and is not retried by itself; a lost answer does not open a second pull request; a rewritten base stops the push; external requests and unknown tool results are recorded | `tests/test_repository.py`, `tests/test_review_inbox.py`, `tests/test_tool_runtime.py` | test, with local Git repositories and a stand-in for GitHub | A real GitHub repository and token (R23); a real provider; a real passkey device |
| M114: a mission reads back in order without running anything; failures keep a reason; after a model timeout, an unavailable provider, a lost database or a dropped tool connection the records agree and nothing outside is repeated | `tests/test_replay.py`, `tests/test_failures.py`, `tests/test_concurrency.py` | test, with injected faults | Faults on real networks and computers; missions longer than 2,000 events |
| M115: one task takes one model call; request size is bounded; reports name their conditions and keep unknown tokens unknown | `tests/test_overhead.py`, `tests/test_benchmark.py`, `docs/performance.md` | test and synthetic measurement, no model | Real token use, cost, speed or answer quality; other computers |

## Runs

| Date | What ran | Result | Where |
|---|---|---|---|
| 2027-01-01 | Full test suite at the M112 commit | 774 passed, 7 skipped | Linux container, Python 3.12, local PostgreSQL |
| 2027-01-01 | Fourteen browser checks in `examples/` (office, approvals, control centre, first mission, places, trail, refresh, quality, memory, instructions, templates, membership, chat), after folding the decision history | all passed | Same container, Chromium |
| 2027-01-01 | Full test suite after the review fixes, in four parts | 785 passed, 7 skipped | Linux container, Python 3.12, local PostgreSQL |
| 2027-01-01 | Six browser checks of the changed screens (control centre, approvals, office, first mission, refresh, office work) | all passed | Same container, Chromium |
