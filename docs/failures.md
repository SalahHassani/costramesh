# What happens when something fails

One valid worker finishes a task, once. Each claim gets a lease, and every request about a run must carry the lease of the current attempt. The database clock decides when a lease ends (90 seconds after the last heartbeat).

| Failure | What happens | What the history shows |
| --- | --- | --- |
| The connection ends before or after the server has a request, also while reporting success | The worker repeats the request with the same key and gets the first answer | One attempt |
| The connection stays away longer than the lease | The worker stops its tool. The run returns to the queue, and another worker can take it | `agent.run.ready`, "The worker stopped responding." |
| An old worker reports after another one took the run, or after its lease ended | Refused with 409. Files that a lost attempt returned earlier stay in the sandbox, but are not part of the result | `agent.report.refused` with the attempt, once per attempt |
| A worker starts again while its old process still runs, or two computers use a copied worker folder | The later start takes over and gets the open runs back in the queue. The earlier one is refused with 410 and ends | `agent.worker.reconnected` with `released` and `replaced` |
| The server stops during an upload | Nothing of the upload is stored. The worker waits, sends it again and reports | One attempt |
| The database is restored from a backup | Runs in progress are cancelled, and all worker keys end. A worker connects again with a new key and gets new work | `agent.run.cancelled`, "Agent run stopped during backup restore." |
| A task changes while an agent works on it | The edit is refused until the run is cancelled. A result of the cancelled run is refused | `agent.run.cancelled`, then `agent.report.refused` |
| The same result arrives twice, or two results at once | One is stored, with its findings once | One `agent.run.verifying` |
| The worker's key is revoked | Every request is refused with 401. The run returns to the queue when the lease ends | `agent.credential.revoked` |
| Attempts run out | The run fails and waits for a person | `agent.run.failed` with the reason |

A workspace revision that a lost attempt returned stays as the newest revision. The next attempt continues from it, and the review covers all changes since the project version.

`tests/test_failures.py` runs these cases, one of them against a server process that is killed. Two real computers and a real network failure are in [real runs](real-runs.md).
