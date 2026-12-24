# Events

Everything important that happens in a protected sandbox leaves an event: a changed mission, a task, a run of an agent, a tool, a file, a review, a budget. An event is stored in the transaction of the change itself. There is no event without its change and no change without its event.

Events are not the only record. Each of these has its own place, because it has other readers and another lifetime:

| Record | Where | For |
| --- | --- | --- |
| Events of missions, tasks and runs | `GET /events` | People and programs that follow the work |
| Security decisions | `GET /security/events` | Who may do what. [Security](security.md) |
| Messages of people and agents | `GET /messages`, `GET /conversations` | The conversation |
| Usage | `GET /usage/attempts` | Tokens, money and time. [Usage](usage.md) |
| Logs of the server | Its standard output | The operator. They hold no content of a sandbox |

## One event

```json
{
  "schema": 1,
  "id": "sbx_…:4812",
  "cursor": 4812,
  "sandbox": "sbx_…",
  "kind": "agent.run.completed",
  "actor": "Owner",
  "source": {"kind": "agent", "name": "agent:5c0e…"},
  "mission": 3,
  "task": "report",
  "run": "91b7…",
  "created": "2026-12-23T18:20:11.402Z",
  "payload": {"run": "91b7…", "attempt": 2},
  "references": [{"type": "run", "id": "91b7…", "url": "/runtime/runs/91b7…"}]
}
```

- `event_id` names the event for good, also after the sandbox ID was rotated. Use it to drop repeated ones. `id` contains the current sandbox ID.
- A restored database that goes on gives new events new names, even when it uses a number again.
- `actor` is the participant whose work it belongs to. `source` is who really caused it: `person`, `agent` or `system`. The database fills it in from the session or key of the request, so no caller can claim another one. Events from before revision 34 say `unknown`.
- `mission` is the revision of the mission at that moment.
- `payload` is small. Results, files and messages stay in their own place, which checks access again. `references` say where.
- `schema` changes when a field changes its meaning or goes away. New fields and new kinds can come at any time, so ignore what you do not know.

## Read after a cursor

`GET /events?after=4812` returns up to 100 events in the order in which they happened, and where to go on:

```json
{"schema": 1, "events": […], "cursor": 4830, "more": false, "reset": false, "history": "6f0c…"}
```

Store `cursor` **after** you have dealt with the events, and ask with it next time. While `more` is true, ask again at once. `limit`, `task` and `kind` narrow the answer. `kind=agent.run` includes `agent.run.completed`. `seconds=20` waits that long for the first event, so a program needs no polling loop.

Store `history` with the cursor and send it back as `history=`. `reset` is true when the database was restored since then, or when your cursor is ahead of it. Without `history`, a restored database that has already passed your cursor cannot be noticed. The answer then starts from the beginning, and what you know from the lost time is no longer true.

An open page gets the same events through its socket. It names the capability `mission-events` and its last cursor as `work_cursor` when it connects, and receives `{"type": "mission-events", "events": […]}`. When it connects again, to any API process, it gets everything in between.

## What is promised

- **Order** holds inside one sandbox. Between two sandboxes there is none.
- **Nothing is left out.** A writer takes its cursor only after it holds the sandbox, so an earlier event can never appear behind a cursor that a reader has passed. The database does this in a trigger, so new code cannot forget it.
- **An event can arrive twice**, for example when a connection ends before the reader has stored its cursor.
- Events stay as long as their sandbox. [Retention](retention.md)

## Between processes

A trigger tells all API processes through PostgreSQL's `LISTEN` and `NOTIFY` that a sandbox has news. The notice holds only the sandbox. Each process listens with one connection and wakes its own pages and waiting requests, which then read the table with their own access.

A notice may be lost, so nothing depends on it. Pages look every two seconds in any case, also to notice that their access has ended. A process tests its connection every 20 seconds. When no notice comes back within a minute, it asks the table four times a second until notices arrive again. A connection pooler in transaction mode swallows notices and therefore leads to this slower way. Give the API a direct connection.

[How fast this is](performance.md#events)
