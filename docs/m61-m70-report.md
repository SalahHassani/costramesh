# M61 to M70: report of the work

One section for each milestone, written when it was finished. The [plan and audit](design/m61.md) came first. [Runs left to a person](real-runs.md) lists what needs credits, a second computer or somebody else. "Done" means that the code exists and that the tests named here passed. It does not mean that a real model or a second host has used it.

Full suites were run on a Linux computer with four cores, embedded PostgreSQL 16 and Docker.

| Milestone | State | Commit |
| --- | --- | --- |
| [M61 · Validation with real agents](#m61--validation-with-real-agents) | Done, no real model used yet | `feat(m61)` |

The commit column has the start of the commit message, because a commit cannot contain its own hash. `git log --oneline --grep 'm61'` shows the hash.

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
| Docs | [Validation](validation.md), [real runs](real-runs.md#4-all-missions-with-real-agents-m53-m61) |
| Remaining | Section 4 of the real runs |
