# What an agent can do

"It supports browsers" can mean that someone wrote it into a profile, that its program could do it, that you allow it, that it would work right now, or that somebody saw it work. CostraMesh keeps these apart, in the same way for agents it runs itself, Claude Code, Codex and any later runtime.

| Level | Question | Who decides |
|---|---|---|
| Declared | Does someone say so? | The profile, or the worker when it connects |
| Runtime | Can the program do it at all? | The contract for agents that CostraMesh runs. The worker for others. Empty if it did not say |
| Granted | Does this sandbox allow it? | The profile's permissions and the tool access that you gave |
| Available | Would it work now? | Calculated: allowed, possible, not paused, connected, and nobody noted that it fails |
| Verified | Did it work? | An accepted result of a task that needed it, or a person's check |

A worker's announcement never gives a right. It can only make a run impossible, not possible.

## Capabilities

`GET /capabilities` returns the list with what each one promises and, as important, what it does not. For example `commands.run` says nothing about network access or your browser, and `web.read` has no sign-in and no downloads.

- Rights come from the profile: `task.execute`, `task.plan`, `task.delegate`, `task.review`, `agent.message`, `knowledge.read`, `knowledge.publish`.
- Abilities come from the program and its tools: `files.read`, `files.return`, `code.edit`, `commands.run`, `run.isolated`, `web.read`, `session.resume`, `usage.cost`.
- `skill:python` is a skill from the profile. No program can confirm it, only proof can.
- `tool:file.read` is a connected tool.

`GET /agents/{id}/capabilities` answers all five questions for one agent. In the office, open an agent and then **What it can do**.

## Proof

A submitted result proves nothing. When a person accepts it, it verifies the skills and needs of its task. A coordinator can also record a check by hand, with a note and optionally the run: "It works" or "It does not work". The newest entry counts.

Proof belongs to the program version, or to the model, that did the work. It ends when that changes, and after 90 days. An entry that something does not work blocks tasks that need it until a newer proof says otherwise.

## What a task needs

`requires` on a task lists capabilities. With `"verified": true` a claim is not enough.

```json
{"requires": [{"capability": "commands.run"}, {"capability": "skill:python", "verified": true}]}
```

The needs are checked when an agent is suggested or delegated to, when a run starts, and when a worker asks for work. If one worker of an agent cannot do it and another can, the run waits for the one that can. A run also has to allow what its task needs, for example commands. The error names what is missing.

Not covered: the contract does not test a program by itself. An announcement of a real tool is compared with reality only by accepted work or by a person.

The [agent contract](agent-contract.md) shows these levels together with an agent's state, workload, formats and limits.

## Adding a runtime

A worker sends its abilities as `capabilities` when it registers. `files.read`, `files.return` and `code.edit` are part of the worker protocol and need no announcement. Unknown names are kept but have no effect. In `bridges/runtimes.py`, a runtime lists its own in `features`.
