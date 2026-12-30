# External agent milestones: status

This page is updated with every milestone commit. It separates what automated tests cover from what a real agent has done.

## Milestones

| Milestone | State | Tested |
|---|---|---|
| M37 · Audit and architecture | Done | Baseline: 121 tests passed, 1 skipped. [Audit](../design/m37.md) |
| M38 · Sandbox gateway | Done | A scripted worker over the real HTTP interface: connect, claim, progress, files, code changes, results, reconnection, lost worker, pause, cancel, mission stop, revocation, isolation between sandboxes. Full suite: 130 passed, 1 skipped |
| M39 · Claude Code | Done | The local worker against a real sandbox with a scripted tool: files, code changes, usage, question and resume, cancel including child processes, timeout, usage limit, revocation, command rules. The connect screen in a phone sized browser. Full suite: 139 passed, 1 skipped |
| M40 · Codex | Done | The same worker and gateway with a scripted Codex: files, revision in the same session, usage limit, sandbox mode, both tools running at once with separate failures |
| M41 · Mixed teams | Done | Scripted native, Claude Code and Codex agents in one mission: order, parallel work, assignment by capability, runtime and workload, delegation and reviews across tools, replacement of a failed or disconnected worker, moving work, reading earlier code. Full suite: 150 passed, 1 skipped |
| M42 · Agent communication | Done | Scripted agents: Claude Code shares research with Codex, Codex asks a question and continues with the answer, a native agent reviews, and the history is complete after reconnection. Refused messages, unanswered questions, handoffs, and messages that never start work. Full suite: 157 passed, 1 skipped |
| M43 · Management screens | Done | Browser checks on a phone screen: add an agent, connect it, run a task, open its page, pause and resume, all graphs and tooltips, revoke. Graphs also checked by eye with sample data on phone and desktop sizes. Report values tested for native and external agents. Full suite: 160 passed, 1 skipped |
| M44 · Reliability and security | Done | Expired and revoked keys, simultaneous claims and repeated reports, old leases, isolation between sandboxes, permission limits in reports, permissions removed during a run, tool and command approval, usage values, artifact content, server restart in the middle of a mission, and a restored backup. Full suite: 172 passed, 1 skipped |

## Real agent runs

Real runs use the plan of the person who is signed in to each tool. They are kept small.

| Run | State |
|---|---|
| Codex 0.179.0 on its own: small task, resumed session, structured result, write outside its folder refused | Done |
| Claude Code 2.1.345 on its own: small task, structured result, read outside its folder refused | Done |
| Claude Code 2.1.345 repairs a small program through the gateway and returns the change, report and usage | Done |
| Codex 0.179.0 repairs a small program through the gateway, at the same time as Claude Code in the same sandbox | Done |
| Claude Code and Codex exchange a question and an answer | Done, in the mission below |
| Customer feedback application (`examples.feedback_mission`): Claude Code researches, Codex asks a question and builds, tests run in a container without network, Claude Code reviews as QA, the coordinator approves the code and accepts the mission. After a server restart, identities, tasks, messages, files, reviews and code are unchanged | Done with Claude Code 2.1.345 and Codex 0.179.0 |
| The same mission with a **native** QA agent | Outstanding. The native agent needs a real model, either a local Ollama model or a paid API key. The code is ready, see below |

The coordinator's decisions in the feedback mission were taken by the example script. A person can take the same decisions in the office.

To finish the outstanding run, start the server with a Python test image ([setup](../coding.md)) and use one of these:

```sh
python -m examples.feedback_mission --model claude=haiku --qa ollama:MODEL
ANTHROPIC_API_KEY=... python -m examples.feedback_mission --model claude=haiku --qa anthropic:MODEL
```

## Notes

- In the first try of the feedback mission, Claude Code passed Codex's question on to a person instead of guessing. The run waited correctly, and the example now answers such questions.

- The audit recorded that Claude Code was not signed in. It has been signed in since.
