# Evidence register

What is claimed, and what shows it. A capability with no row here has not been checked for this release. The [validation report](validation-report.md) sums it up, with the limits and open risks. Kinds of evidence: **test** (automated, scripted agents and fixtures, no model), **browser** (a scripted browser run), **local model**, **real provider**, **people**. Runs that need credits, people or devices are in [real runs](real-runs.md), and none of them is counted here until it has a record.

| Claim (v0.2.0) | Evidence | Kind | Not shown |
|---|---|---|---|
| M126: a goal given only as a PDF reaches a plan; text of txt, code, notebook, Word and PDF files; entity and unpack bombs, a time limit and restricted files; a waiting question holds back an agent's plan | `tests/test_reading.py` | test, with a scripted planner and made-up files | A real model asking good questions; large real documents; scanned pages; the memory limit on macOS and Windows |
| M127: one goal runs to finished tasks with 1, 2 and 4 agents, without the office; nobody able; a lost agent; a person's own choice stays; asking for a plan gives no lasting right | `tests/test_team_plan.py` | test, with scripted agents | Real assistants proposing good plans; whether a team does better than one agent |
| M109: one inbox for decisions, with history; a repeated external request waits once; of two decisions at once on a new member one counts; an accepted board result is in the history; a member who is not a coordinator cannot decide an external request | `tests/test_review_inbox.py`, `tests/test_control_room.py`, `tests/test_review_fixes.py` | test | Two decisions at once on the other kinds; use by a person; a real passkey device |
| M110: limits are enforced and what is cut is said; a missing token count keeps the answer and stays unknown; wrong settings are refused | `tests/test_context_limits.py`, `tests/test_reliable_calls.py`, `tests/test_review_fixes.py` | test, with fixed provider replies | Real providers; whether shortened tasks give as good answers; the bytes-per-token figure for non-Latin text |
| M111: five setup steps; Check setup tells a wrong setting from something not running; a missing or unreadable key has a recovery; no key value in the answer | `tests/test_onboarding.py`, `tests/test_review_fixes.py` | test, with fixed refusals | A new user finding their way (pilot, M117) |
| M112: one stage for each state; a board task moves into the mission once; a board result waits in the inbox | `tests/test_one_task_system.py`, `tests/test_control_room.py`, `tests/test_planning.py`, `tests/test_review_fixes.py` | test | Whether people understand the words (pilot, M117) |
| M109 and M111 screens load without script errors from a fresh copy started with `./costra start` | scripted browser walk, 2027-01-01, Linux container | browser | Other browsers, phones, macOS, Windows |
| M113: accepting does not publish; one decision per commit; a failed publication is not shown as done and is not retried by itself; a lost answer does not open a second pull request; a rewritten base stops the push; an approval can be taken back and ends with the access of who gave it or a restore; external requests and unknown tool results are recorded | `tests/test_repository.py`, `tests/test_review_inbox.py`, `tests/test_tool_runtime.py` | test, with local Git repositories and a stand-in for GitHub | A real GitHub repository and token (R23); a real provider; a real passkey device |
| M114: a mission reads back in order without running anything; failures keep a reason; after a model timeout, an unavailable provider, a lost database or a dropped tool connection the records agree and nothing outside is repeated | `tests/test_replay.py`, `tests/test_failures.py`, `tests/test_concurrency.py` | test, with injected faults | Faults on real networks and computers; missions longer than 2,000 events |
| M115: one task takes one model call; request size is bounded; reports name their conditions and keep unknown tokens unknown | `tests/test_overhead.py`, `tests/test_benchmark.py`, `docs/performance.md` | test and synthetic measurement, no model | Real token use, cost, speed or answer quality; other computers |
| M117: a pilot can be run: plan, participant tasks, feedback form and an empty findings register | `docs/pilot/README.md` | preparation only | **The pilot itself: no outside developer has used this version** (R27) |
| M118: native runs at once follow the worker lanes, not the number of agents; two coordinators at once start and accept a task once | `tests/test_team_size.py`, `docs/team-sizing.md` | test and synthetic measurement, no model | Whether a team does better than one agent (R26); real people working together; external tools |
| M119: clean install, upgrade from 0.1.0, backup, restore, roll back and a killed server work; a failed start or update says why | `tests/test_local_run.py`, `docs/operations-check.md` | test, and one run by hand in a Linux container | macOS, Windows, a second computer, an update while work runs, long use |
| M120: a 0.2.0 package builds, verifies and starts, and holds no secret that a pattern search finds | `docs/releases/v0.2.0-qualification.md` | run by hand, with a throwaway key | The project signing key; GitHub checks on the final commit; the release itself |
| A chat assistant is not talked past by another; a refused task action says who may do it; text files and waiting work without tricks | `tests/test_chat_bridge.py`, `docs/runs/two-chats.md` | test, and two runs with Claude chats | Claude Code or Codex on a person's computer; whether it holds for other jobs |

## The product before M109

Tests for these are older and run with the full suite. None of them involved a person's real work or a real model.

| Claim | Evidence | Kind | Not shown |
|---|---|---|---|
| `./costra` starts, updates with a backup and goes back when a step fails | `tests/test_local_run.py`, `tests/test_processes.py` | test | macOS, Windows |
| A release package is refused when it was changed or signed with another key | `tests/test_release_package.py`, `tests/test_release.py` | test | The published package on another computer |
| A backup restores, and old keys stay dead | `tests/test_disaster.py`, `tests/test_failures.py` | test | The Compose drill with two deployments; a second computer |
| Missions, plans and tasks run from proposal to acceptance | `tests/test_missions.py`, `tests/test_planning.py`, `tests/test_orchestration.py` | test | Useful results from real models |
| Agents ask, hand over, review and share records | `tests/test_agent_collaboration.py`, `tests/test_teamwork.py`, `tests/test_shared_memory.py` | test | Whether a team does better than one agent |
| Rights, passkeys and approvals are enforced, also against a stolen or replayed key | `tests/test_rights.py`, `tests/test_passkeys.py`, `tests/test_security.py`, `tests/test_adversary.py` | test | An outside review; a real passkey device |
| A worker keeps an agent inside its folder or container | `tests/test_isolation.py`, `tests/test_worker_safety.py` | test; container cases skip without Docker | A hostile real tool |
| A second computer can join with one line | `tests/test_connect.py`, `tests/test_agent_package.py`, `tests/test_remote_agents.py` | test, on one computer | A second computer (R24) |

## Runs

| Date | What ran | Result | Where |
|---|---|---|---|
| 2027-01-01 | Full test suite at the M112 commit | 774 passed, 7 skipped | Linux container, Python 3.12, local PostgreSQL |
| 2027-01-01 | Fourteen browser checks in `examples/` (office, approvals, control centre, first mission, places, trail, refresh, quality, memory, instructions, templates, membership, chat), after folding the decision history | all passed | Same container, Chromium |
| 2027-01-01 | Full test suite after the review fixes, in four parts | 785 passed, 7 skipped | Linux container, Python 3.12, local PostgreSQL |
| 2027-01-01 | Six browser checks of the changed screens (control centre, approvals, office, first mission, refresh, office work) | all passed | Same container, Chromium |
| 2027-01-01 | Full test suite at the M115 commit with the M116 documents | 801 passed, 3 failed, 7 skipped: two lists in the docs were out of date and one test stub lacked a new field. All three fixed and rerun | Linux container, Python 3.12.3, local PostgreSQL, no Docker daemon |
| 2027-01-01 | A fresh copy started with `./costra start`, then all eighteen browser checks of the CI list, and a walk over the publish, unknown-result and Replay screens (the first two with made-up inbox entries) | all passed | Same container, Playwright 1.66.1 with an installed headless Chromium of an older build |
| 2027-01-01 | Full test suite after the review fixes of M113 to M116, in three parts | 811 passed, 7 skipped. The page script changed once more after it; the tests that read page files were run again and passed | Linux container, Python 3.12.3, local PostgreSQL, no Docker daemon |
| 2027-01-01 | Publish a change from Approvals, read its diff on the task and take the approval back, with a scripted agent | passed | Same container, headless Chromium |
| 2027-01-01 | Full test suite at the M120 candidate, in four parts. The browser checks were not run again: no screen changed after M116 and its review | 816 passed, 3 failed, 7 skipped: three test stand-ins did not take the new worker lanes. Fixed, and their files passed again | Linux container, Python 3.12.3, local PostgreSQL, no Docker daemon |
| 2027-01-01 | Full test suite after the security check (S17 to S23), in four parts | 842 passed, 7 skipped | Linux container, Python 3.12, local PostgreSQL, no Docker daemon |
| 2027-01-01 | Ten browser checks (security, approvals, coding, office, office work, trail, control centre, places, membership, quality), and the notice for a cut change with a made-up answer | all passed | Same container, headless Chromium |
| 2027-01-01 | M121: `tests/test_start.py` with the security, planning, template and mission tests, and the browser checks start (1280 and 390 px), places, first mission, refresh and membership | all passed | Linux container, Python 3.12, local PostgreSQL, headless Chromium |
| 2027-01-01 | M122: `tests/test_mcp_http.py` with the MCP bridge, chat, membership, security and layout tests, and the start browser check | all passed with JSON-RPC requests; no real assistant was connected | Linux container, Python 3.12 |
| 2027-01-01 | M123: `tests/test_agreements.py` with the security, lifecycle, rights, room, membership and MCP tests, and the browser checks team, start and places | all passed with scripted assistants | Linux container, Python 3.12, headless Chromium |
| 2027-01-01 | M124: `tests/test_extensions.py` with the security, lifecycle, template, MCP and layout tests, and the browser checks extensions and team | all passed with scripted assistants; no tool server was connected | Linux container, Python 3.12, headless Chromium |
| 2027-01-01 | M125: `tests/test_result.py` (with a scripted two-chat run over a real server), agreement and layout tests, and the team browser check | all passed; no real assistant was run | Linux container, Python 3.12, headless Chromium |
