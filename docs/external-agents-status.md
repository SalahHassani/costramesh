# External agent milestones: status

This page is updated with every milestone commit. It separates what automated tests cover from what a real agent has done.

## Milestones

| Milestone | State | Tested |
|---|---|---|
| M37 · Audit and architecture | Done | Baseline: 121 tests passed, 1 skipped. [Audit](design/m37.md) |
| M38 · Sandbox gateway | Done | A scripted worker over the real HTTP interface: connect, claim, progress, files, code changes, results, reconnection, lost worker, pause, cancel, mission stop, revocation, isolation between sandboxes. Full suite: 130 passed, 1 skipped |
| M39 · Claude Code | Not started | |
| M40 · Codex | Not started | |
| M41 · Mixed teams | Not started | |
| M42 · Agent communication | Not started | |
| M43 · Management screens | Not started | |
| M44 · Reliability and security | Not started | |

## Real agent runs

Real runs use the plan of the person who is signed in to each tool. They are kept small.

| Run | State |
|---|---|
| Codex 0.179.0 on its own: small task, resumed session, structured result, write outside its folder refused | Done |
| Claude Code 2.1.345 on its own: small task, structured result, read outside its folder refused | Done |
| Claude Code completes a CostraMesh task | Outstanding (M39) |
| Codex completes a CostraMesh task | Outstanding (M40) |
| Claude Code and Codex at the same time | Outstanding (M40) |
| Final demonstration: customer feedback application with Claude Code, Codex and a native QA agent | Outstanding. The native agent needs a real model, either a local Ollama model or a paid API key |

## Notes

- The audit recorded that Claude Code was not signed in. It has been signed in since.
