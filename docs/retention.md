# Data lifecycle

What CostraMesh keeps, for how long, and how to back it up. `lifecycle.py` holds the class of every table, and a test fails when a new table has none.

| Class | Examples | Kept |
|---|---|---|
| Active state | Tasks, agents, members, leases, grants, usage limits | As long as the sandbox |
| Temporary | Request keys of workers, used nonces, failed wakeups, old heartbeats | Request keys 1 day, failed wakeups 7 days, the rest until they expire |
| Mission history | Messages, runs, tool calls, code drafts, [agent memory](memory.md), [shared memory](shared-memory.md) | As long as the sandbox. Agent memories with an end go 30 days after it. Shared records are never removed on their own, only corrected by newer ones. You can archive tool calls and code drafts of accepted missions, see below |
| Audit and security | Audit log, mission events, reviews, credentials (as digests), approvals | As long as the sandbox. Never removed on their own |
| Deliverable | Files, approved code versions, knowledge | As long as the sandbox. Never removed on their own |
| Analytics | Usage of each step, daily table sizes | Usage as long as the sandbox, sizes 400 days |

A sandbox that expires or is closed is removed with everything in it, audit log included. Only signed [audit copies](audit-trail.md#copies) stay, for as long as you set. Export or back up first what you need. Persistent sandboxes do not expire.

Cleanup runs every hour in each API process, in small transactions. One process does the work and the others skip that round. It does not depend on workers connecting.

## Archive old history

This is off by default. Set both variables for the API:

| Variable | Meaning |
|---|---|
| `MESH_KEEP_HISTORY_DAYS` | Days after the last activity of an accepted mission. `0` keeps everything |
| `MESH_ARCHIVE_DIR` | Private folder for the archives, outside the database folder |

A mission qualifies when a person accepted its current objective, no task, run or code workspace is open, and nothing happened for that many days. Then the input and output of its tool calls, and the code drafts between the first and the decided version, move to `sandbox-<n>/history-<time>.jsonl.gz`. The rows are deleted only after the archive is on the disk. The mission timeline records the file name, its SHA-256 and the number of rows. Archives hold private data and are not encrypted.

## Watch the size

```sh
python -m lifecycle report .data/postgres      # stop the application first
DATABASE_URL=... python -m lifecycle report    # external PostgreSQL, while it runs
```

The report lists every table with its class, size, estimated rows and growth over 30 days (`--days`). `run` does one round of cleanup now. PostgreSQL reuses freed space inside its files, so files do not shrink by themselves.

## Backup policy

- Back up daily, and before each upgrade. Keep 7 daily, 4 weekly and 6 monthly archives, with one copy on another computer. You can lose at most the work since the last backup.
- Check each archive after making it. `verify` restores it into a temporary database, compares every table and counter, and removes it again:

```sh
python -m recovery backup .data/postgres --archive "$HOME/mesh-backups/$(date +%F)"
python -m recovery verify --archive "$HOME/mesh-backups/$(date +%F)"
```

- Keep the vault key in another place than the archives. Provider keys cannot be read without it.
- A real restore cancels work that was running and revokes worker keys and invitations. See [Backup and recovery drill](release.md#backup-and-recovery-drill).
- These commands serve the built-in database. External PostgreSQL needs its operator's own backups.
