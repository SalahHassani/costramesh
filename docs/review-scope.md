# Security review: scope (M108)

State: **read once on 2026-12-31 by a second AI model that did not write the code.** That is a check inside this project and **not an independent or outside review**, and nothing here may call it one. An outside review has not been made. [R9](real-runs.md) says what an outside person should do.

Read was the commit "stop and status work without /proc" (M108). The fixes are in the commits after it. S and A numbers are in [the threat model](threat-model.md#findings).

To repeat it, read [the threat model](threat-model.md) and [the attack surface](attack-surface.md) first, take one commit and write it here.

| Area | Code | Questions | Status |
| --- | --- | --- | --- |
| Server and routes | `server.py`, the routes in each folder | Does any route act or answer without the right? Are sandboxes kept apart? Limits on size and rate? | read; S8 fixed; A2, A3, A15 open |
| Chat | `agents/chat_turns.py`, `join.py` | Can text of others steer an agent to use rights, leak keys or run forever? | read; S8 fixed; A8, A13 open |
| Sign-in and passkeys | `security/access_control.py`, `security/passkeys.py` | Sessions, replay, origin checks, removal of a device | read; S9, S10, S12 fixed; A12, A14 open. Signatures were tested with a simulated device only |
| Member-key recovery | `server.py`, owner actions | Can anyone but the owner get a key? Are old keys dead? | read; S9 fixed |
| Connection codes | `agents/connect.py`, `join.py` | Guessing, reuse, expiry, what the printed command trusts | read; S11, S13 fixed |
| Agent isolation | `bridges/`, `core/work_records.py`, trust rules | Escape from the container or the folder; work of another member on an uncontained worker | read, and the container tests run; no finding; A7, A8 open. No attempt to break the container itself |
| Database | `core/app_role.py`, `schema.py`, `db_roles.py` | What the app account can change; queries without the sandbox | read; every query of a sandbox names it; no finding; A5 open |
| Public receipts | `missions/receipts.py`, `verify_receipt.py` | Private text or secrets published; forged, expired or revoked receipts accepted | read in the check of M105; S8 fixed here. Removal of private text can miss things |
| Phone notices (new) | `web/notify.py` | Anything private in a notice; where the server can be made to send | read; S14 fixed |
| Upward calls (new) | `core/hooks.py` | Can a check be skipped because nothing, or the wrong thing, provides it? | read, and the code before and after the move compared; no finding |

Only the routes, their rights and their queries were read of `missions/` (planning, teamwork, workspaces, checks), `knowledge/`, `agents/agent_runs.py`, `agents/agent_runtime.py` and `agents/tool_runtime.py`. Not looked at then: `bridges/remote.py`, the TypeScript client, the example scripts, and the dependencies beyond the automatic check.

## For each finding

Severity (serious, medium, low), how to reproduce it, the impact, and either the fix with its test or why it stays open and how to limit it. Every serious finding is fixed or listed openly in [the threat model](threat-model.md#findings). Set each row above to what was done, and leave out nothing that was not looked at.

Added after that reading, and read on 2027-01-01 by a second AI model that did not write it (again not an independent review): the decision to publish (`missions/repositories.py`, `bridges/repository.py`), the record of external requests and of unknown tool results (`security/outbound.py`, `agents/tool_runtime.py`) and the replay (`missions/replay.py`). Nobody without the right could publish, and the replay writes and sends nothing. S15 and S16 were found and fixed.

## Check of the whole product, 2027-01-01

Read by a second AI model of the project at the 0.2.0 candidate (M120), with M117 to M120. **Not an independent or outside review.** Findings S17 to S23.

- **Read:** the server and its routes, sign-in and passkeys, roles and file grants, the agent gateway and the worker programs in `bridges/` (now with `bridges/remote.py`), tools and plugins, outside requests, containers and their proxy, workspaces and Git, chat, shared memory, receipts, recovery, the production setup, and the page scripts for sign-in, chat, the office, approvals and files.
- **Searched only, for known dangerous patterns or for who may call a route:** `agents/ledger.py`, `agent_registry.py`, `capabilities.py`, `knowledge/agent_memory.py`, `security/audit_chain.py`, and the page scripts for missions, team tools and charts. Dependencies were checked with `pip-audit` and `npm audit`: no known vulnerability that day.
- **Not read:** scheduling, model choice, handover and worker internals in `agents/`, analytics, evaluation and replay in `missions/`, `lifecycle.py`, `doctor.py`, `schema.py`, the release programs, `web/circles.py`, the TypeScript client and the examples.
- **Not tested:** a real container (no Docker here), a real passkey device, a real model or coding tool under attack, a public address, and breaking out of a container.

## Last check before 0.2.0, 2027-01-01

Read by an AI model of the project that had not built M121 to M130. **Not an independent or outside review.** Findings S24 to S28.

- **Read:** `bridges/mcp_http.py`, `bridges/mcp_server.py`, `knowledge/reading.py`, the file routes, `missions/` agreements, extensions, brief, live view and coordination, saving in `bridges/repository.py`, `join.py --folder`, the changes since M116 in `server.py` and `agents/`, and the page scripts that changed.
- **Not read again:** what the check above had read and nobody changed.
- **Not tested:** attacks on the PDF library itself, a server on a public address, a hostile assistant over a long time, macOS and Windows, where reading a file has no memory limit.
