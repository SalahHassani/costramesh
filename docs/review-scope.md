# Security review: scope (M108)

State: **the review has not been made.** This says what it has to cover.

It should be done by someone who did not write the code. A second model working for this project can find real faults, but it is **not an independent or outside review**, and nothing here may call it one. [R9](real-runs.md) says what an outside person should do.

Read [the threat model](threat-model.md) and [the attack surface](attack-surface.md) first. Review one commit and write its hash here.

| Area | Code | Questions | Status |
| --- | --- | --- | --- |
| Server and routes | `server.py`, the routes in each folder | Does any route act or answer without the right? Are sandboxes kept apart? Limits on size and rate? | not reviewed |
| Chat | `agents/chat_turns.py`, `join.py` | Can text of others steer an agent to use rights, leak keys or run forever? | not reviewed |
| Sign-in and passkeys | `security/access_control.py`, `security/passkeys.py` | Sessions, replay, origin checks, removal of a device | not reviewed |
| Member-key recovery | `server.py`, owner actions | Can anyone but the owner get a key? Are old keys dead? | not reviewed |
| Connection codes | `agents/connect.py`, `join.py` | Guessing, reuse, expiry, what the printed command trusts | not reviewed |
| Agent isolation | `bridges/`, `core/work_records.py`, trust rules | Escape from the container or the folder; work of another member on an uncontained worker | not reviewed |
| Database | `core/app_role.py`, `schema.py`, `db_roles.py` | What the app account can change; queries without the sandbox | not reviewed |
| Public receipts | `missions/receipts.py`, `verify_receipt.py` | Private text or secrets published; forged, expired or revoked receipts accepted | not reviewed |
| Phone notices (new) | `web/notify.py` | Anything private in a notice; where the server can be made to send | not reviewed |
| Upward calls (new) | `core/hooks.py` | Can a check be skipped because nothing, or the wrong thing, provides it? | not reviewed |

## For each finding

Severity (serious, medium, low), how to reproduce it, the impact, and either the fix with its test or why it stays open and how to limit it. Every serious finding is fixed or listed openly in [the threat model](threat-model.md#findings). Set each row above to what was done, and leave out nothing that was not looked at.
