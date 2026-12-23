# External agent milestones: status

This page is updated with every milestone commit. It separates what automated tests cover from what a real agent has done.

## Milestones

| Milestone | State | Tested |
|---|---|---|
| M37 · Audit and architecture | Done | Baseline: 121 tests passed, 1 skipped. [Audit](design/m37.md) |
| M38 · Sandbox gateway | Done | A scripted worker over the real HTTP interface: connect, claim, progress, files, code changes, results, reconnection, lost worker, pause, cancel, mission stop, revocation, isolation between sandboxes. Full suite: 130 passed, 1 skipped |
| M39 · Claude Code | Done | The local worker against a real sandbox with a scripted tool: files, code changes, usage, question and resume, cancel including child processes, timeout, usage limit, revocation, command rules. The connect screen in a phone sized browser. Full suite: 139 passed, 1 skipped |
| M40 · Codex | Done | The same worker and gateway with a scripted Codex: files, revision in the same session, usage limit, sandbox mode, both tools running at once with separate failures |
| M41 · Mixed teams | Done | Scripted native, Claude Code and Codex agents in one mission: order, parallel work, assignment by capability, runtime and workload, delegation and reviews across tools, replacement of a failed or disconnected worker, moving work, reading earlier code. Full suite: 150 passed, 1 skipped |
| M42 · Agent communication | Done | Scripted agents: Claude Code shares research with Codex, Codex asks a question and continues with the answer, a native agent reviews, and the history is complete after reconnection. Refused messages, unanswered questions, handoffs, and messages that never start work. Full suite: 157 passed, 1 skipped |
| M43 · Management screens | Done | Browser checks on a phone screen: add an agent, connect it, run a task, open its page, pause and resume, all graphs and tooltips, revoke. Graphs also checked by eye with sample data on phone and desktop sizes. Report values tested for native and external agents. Full suite: 160 passed, 1 skipped |
| M44 · Reliability and security | Not started | |

## Real agent runs

Real runs use the plan of the person who is signed in to each tool. They are kept small.

| Run | State |
|---|---|
| Codex 0.179.0 on its own: small task, resumed session, structured result, write outside its folder refused | Done |
| Claude Code 2.1.345 on its own: small task, structured result, read outside its folder refused | Done |
| Claude Code 2.1.345 repairs a small program through the gateway and returns the change, report and usage | Done |
| Codex 0.179.0 repairs a small program through the gateway, at the same time as Claude Code in the same sandbox | Done |
| Claude Code and Codex exchange a question and an answer | Outstanding, part of the final demonstration |
| Final demonstration: customer feedback application with Claude Code, Codex and a native QA agent | Outstanding. The native agent needs a real model, either a local Ollama model or a paid API key |

## Notes

- The audit recorded that Claude Code was not signed in. It has been signed in since.
