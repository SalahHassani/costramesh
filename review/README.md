# For an outside security reviewer

- **Threat model:** [docs/threat-model.md](../docs/threat-model.md) and [docs/security.md](../docs/security.md). The model was written before the group chat, so also read [chat](../docs/chat.md), [passkeys](../docs/passkeys.md) and [a stronger server](../docs/strength.md).
- **Every address and what it asks for:** [docs/attack-surface.md](../docs/attack-surface.md).
- **Attack tests:** `tests/test_security.py`, `test_isolation.py`, `test_leaks.py`, `test_connect.py`, `test_passkeys.py`, `test_rights.py`, `test_strength.py`.
- **Setup:** `./costra start`, then `python -m pytest -q` in `.venv`. Run as a non-root user with Python 3.12.

## Where we are least sure

1. A Codex chat agent runs read-only and can still read local files.
2. With passkeys, the raw member key still signs in, reads and writes. Only risky actions ask for the passkey.
3. With local data, anybody who reads the data folder can sign in as the database owner.
4. Connect codes, passkey recovery and owner recovery: ways to take over a member.
5. Member limits count per server process.

Report findings privately to the owner of the repository, not in a public issue.
