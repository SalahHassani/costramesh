# How the code is arranged

| Folder | What is in it | May import |
|---|---|---|
| `core/` | Database account, events, hashing, redaction, and the work records that every level reads | `core` |
| `security/` | Who may do what, passkeys, the vault and the records of it all | `core`, `security` |
| `knowledge/` | Sandbox knowledge and agent memory | the four below |
| `agents/` | Profiles, runs, tools, workers and the gateway | the four below |
| `missions/` | Plans, tasks, reviews, workspaces and receipts | the four below |
| `web/` | The browser's files (`web/static/`) and the routes that serve only pages | anything in a folder |

"The four below" are `core`, `security` and the three of `knowledge`, `agents` and `missions`. Those three use each other, module by module and without a cycle.

The files at the top are what a person runs (`server.py`, `join.py`, `recovery.py`, `lifecycle.py`, `doctor.py` and the other commands) and `schema.py`, which puts the tables of all folders together. No folder imports them, except two that hold a shared format and a shared calculation (`verify_receipt.py`, `efficiency.py`). The command names did not change.

`tests/test_layout.py` fails when a module can import its way back to itself, when a folder imports more than the table allows, or when a call through `core/hooks.py` has nothing that provides it.

## Calls that go upwards

A module sometimes needs one thing from a module above it, such as asking the reviews before a result is accepted. The upper module hands that function down with `@hooks.provides(name)`. A call that nothing provides raises an error, so a check cannot be skipped silently. Add a new one to `hooks.NEEDED`.
