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
| The model does not answer in time | The run waits as unknown for a person. It is not sent again by itself | `agent.run.indeterminate` with the attempt |
| The connection to a tool drops during a call that changes something | The action is unknown until a person says whether it happened (**Review**) | `agent.tool.indeterminate`, then `agent.tool.checked` |
| The database is unreachable for a moment | The server's background work tries again. A step that was not claimed was not sent | One attempt |

A workspace revision that a lost attempt returned stays as the newest revision. The next attempt continues from it, and the review covers all changes since the project version.

`tests/test_failures.py` runs these cases, one of them against a server process that is killed. Two real computers and a real network failure are in [real runs](real-runs.md).

## Read a mission back

**Missions → a mission → Replay** lists what was recorded, in order: events, tool calls, and what did not finish with the reason that was stored. For coordinators it also names records that disagree, such as a run whose state no event explains.

Limits:

- It is a reading, not a second run. No model is asked, no tool is called and nothing is written. A mission cannot be run again from it: a model answers differently, and files, repositories and services outside have moved on.
- It shows what the sandbox kept. What an agent did on its own computer is known only from what its worker reported. Details that were erased on request, or moved to the archive, are not in it.
- It shows up to 2,000 events at a time; `?after=CURSOR` gives the next ones. The run list and the tool calls are cut at 2,000 as well.
- The check for disagreements finds impossible or unexplained changes of state and tool results without an event. It is not proof that nothing else was altered; the [audit trail](audit-trail.md) checks that.

The faults above are switched on by tests (`tests/faults.py`). A running server has no switch that breaks it.
