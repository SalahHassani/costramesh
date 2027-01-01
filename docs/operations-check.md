# Install, upgrade, backup and recovery: what was tried

2027-01-01, one Linux x86-64 container, Python 3.12.3, local database, a user that is not root. Each step was run by hand with `./costra`, as written.

| Tried | Result |
| --- | --- |
| Clean install: `git clone`, `./costra start` | Runs |
| Upgrade: a `v0.1.0` copy with a sandbox, a mission, an agent and a task, then `./costra update` to the commit with M118 | Backup made, updated, the agent and the mission's events still there |
| `./costra backup` and `./costra restore` on the updated copy, started on another port | Runs. Old member keys are refused, as said; the owner token gives a new one and the data is there |
| Roll back as the [0.1.0 notes](releases/v0.1.0.md#roll-back) say: `git checkout v0.1.0`, restore the backup from before the upgrade | Runs with the old data |
| Old program on the upgraded data | Refuses: "Newer database schema. Upgrade CostraMesh first." |
| Clean install and the upgrade from `v0.1.0` again, with a file, a mission and a sandbox, to the version that is released (M130 and its fixes), then roll back and restore | Runs, data there |
| Server and database killed, then `./costra start` | Runs, data there |

**Found and fixed:** a failed start now shows the program's own reason, not only where the log is. An update of a copy with commits of its own said "git merge-base failed" and blamed the internet; it now says what is wrong. `./costra doctor` right after the first start said that there was no backup; it now waits for the first one.

## Supported

Linux x86-64 with Python 3.11 or 3.12 and Git. Only 3.12 was used for this page. The upgrade that was tried starts at `v0.1.0`; older database layouts are covered by tests, not by an installation.

## Assumptions to know

- One computer, or hosts that share one PostgreSQL and one vault key ([deployment](deployment.md)).
- The limits on how often one member changes or reads are counted in each API process.

## Not tried

macOS, Windows (WSL), a second computer, a public server, an update while work runs, an installation used for weeks, and the Compose drill (`python -m examples.disaster`, needs Docker).
