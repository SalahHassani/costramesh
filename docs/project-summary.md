# Project summary, M0 to M130

CostraMesh is a workspace on your own computer where people and software agents share a chat, divide work and hand in results that a person accepts. It is a **local preview** and not ready for production. Most parts are first versions.

| Milestones | What they added | More |
|---|---|---|
| M0 to M31 | Sandboxes, tasks, files, protected access, SDKs and bridges, linked servers, agents, knowledge, planning, separate workers | [Summary](archive/m0-m31-summary.md) |
| M32 to M36 | Agents that delegate to each other, connected tools, coding workspaces, benchmark missions, operations pages | [Changelog](../CHANGELOG.md) |
| M37 to M44 | Claude Code, Codex and other programs work on tasks through a gateway | [Report](archive/external-agents-status.md) |
| M45 to M60 | Several servers and workers, containers, cost limits, agent memory, templates | [Report](archive/foundation-status.md) |
| M61 to M70 | Agent contract, budgets, security review by the author, audit trail, shared memory, the office | [Report](archive/m61-m70-report.md) |
| M71 to M80 | Faults fixed, first mission without a model | [Report](archive/m71-m80-report.md) |
| M81 to M90 | Group chat with turns, one-line connect, passkeys, temporary rights, `./costra` | [Chat](chat.md), [One command](local.md) |
| M91 to M98 | Reliable model calls, fewer tokens, instructions from a file, release 0.1.0 prepared | [Release](releases/v0.1.0.md) |
| M99 to M102 | Work on your own Git repository, draft pull requests with proof, a small agent package, tasks from other people | [External agents](external-agents.md) |
| M103 to M105 | A status for every planned real run, a study of one agent against a team (prepared, not run), signed public receipts | [Real runs](real-runs.md), [Study](study.md), [Receipts](receipts.md) |
| M106 to M108 | Three places in a sandbox (Chat, Work, Review), notices on a phone, code in folders, a security review inside the project, guides for macOS and Windows | [Phone](phone.md), [Code](architecture.md), [Review](review-scope.md) |
| M109 to M112 | One review inbox, limits on context, onboarding and repair, one stage for every task | [Office](office.md), [Context](context.md) |
| M113 to M116 | Publication as its own decision, reading a mission back, overhead measurements, evidence register | [Failures](failures.md), [Performance](performance.md), [Evidence](evidence.md) |
| M117 to M120 | Developer pilot prepared and not run, team size, install and recovery, preparing 0.2.0 | [Pilot](pilot/README.md), [Team size](team-sizing.md), [Qualification](releases/v0.2.0-qualification.md) |
| M121 to M125 | Start with a goal, assistants join by address, agreements and hand-ins, extensions, one result card | [Interop](interop.md), [Extensions](extensions.md) |
| M126 to M130 | Goals in any file, questions first, roles shared out, progress beside the chat, work in a folder, one brief for all | [Missions](missions.md), [Context](context.md) |

## What is tested

Automated tests, browser checks, container tests and the Compose setup, all on Linux and with scripted agents and simulated devices.

## What is not tested

- Real Claude Code, Codex or paid models: quality, cost, and whether a team does better than one agent. Only a few small real missions were run.
- A real GitHub pull request, the agent package on a second computer, a public server.
- macOS, Windows, a real passkey device and a real phone.
- New users: the trials have not been held.
- Security by an outside person. The reviews so far were made inside the project.

Steps and status of each run: [runs left to do](real-runs.md). Changes in detail: [changelog](../CHANGELOG.md).
