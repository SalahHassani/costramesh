# Performance and load

`python -m examples.performance` starts its own server with an empty database, measures it for about 40 seconds and removes both. It ends with an error when a limit is missed. CI runs it. Set `MESH_LOAD_SECONDS=60` for a longer run.

The limits are wide, so that a slow shared computer passes them. They catch a lost index, a new lock around everything or files read whole into memory. To compare two versions closely, run both on the same quiet computer and compare the numbers yourself.

## Baseline

2026-12-23, 4 cores of an Intel Xeon at 2.1 GHz, 16 GB of memory, server, database and load on the same machine. One API process.

| Measurement | Result | Limit |
| --- | --- | --- |
| List of tasks, one caller, p95 | 4 to 6 ms | 150 ms |
| Mission progress, one caller, p95 | 5 to 8 ms | 200 ms |
| Claim without work, one caller, p95 | 5 to 7 ms | 150 ms |
| Reads with 8 busy readers, 12 open pages and 4 workers, p95 | 54 to 75 ms, 165 to 230 per second | 1000 ms |
| Heartbeats in the same load, p95 | 85 to 119 ms | 1500 ms |
| Heartbeats with 100 open pages and 31 agents that report every second, in 5 sandboxes, p95 | 0.3 to 0.5 s | 1500 ms |
| Progress notes in the same load, p95 | 0.4 to 0.5 s | 2500 ms |
| Tasks from plan to accepted file, 4 workers in one sandbox | 8 to 10 per second | at least 1 |
| The same, 4 workers in 4 sandboxes | 11 to 15 per second | at least 1 |
| Upload a project of 400 files, 5 MB | 0.3 to 0.4 s | 5 s |
| Worker downloads that code | 0.2 s | 3 s |
| Worker returns it with one change | 0.1 s | 3 s |
| Memory growth of the local worker while it reads 300 MB | below 1 MB | 50 MB |
| Memory growth of the server in the whole run | 11 to 27 MB | 200 MB |

Every finished task was recorded once, also with four workers at the same time.

## What orchestration adds

`python -m examples.overhead` measures what CostraMesh itself adds to a mission. A scripted reply stands in for the model and answers at once, so these numbers are **synthetic**: they show how many model calls a piece of work takes, how much each one sends and how long the server needs around them. They say nothing about a real model's cost, speed or quality.

Method: four small tasks per scenario, each accepted as soon as it is submitted, in one process with an empty database. "Reusable" is the start of a request that an earlier request had already sent, which is what a provider's prompt cache could reuse. Database statements include what the server's own loops ask meanwhile. No provider counted tokens, so none are reported, and bytes are not turned into tokens.

Baseline 2027-01-01, commit after M114, Linux x86_64, 4 processors, Python 3.12.3, three runs:

| Scenario | Model calls | Bytes sent | Largest request | Reusable | Events | Database statements | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, independent tasks | 4 | 6,972 | 1,743 | 3,900 (56 %) | 33 | 990 to 1,470 | 0.8 to 1.2 |
| Four agents, independent tasks | 4 | 6,972 | 1,743 | 3,663 (53 %) | 33 | 860 to 1,550 | 0.6 to 1.2 |
| Four agents, each after the one before | 4 | 8,184 | 2,147 | 3,663 (45 %) | 33 | 1,740 to 2,330 | 1.4 to 1.8 |

What this shows:

- Orchestration makes no model call of its own: one task, one call. No unnecessary call was found in these scenarios, so nothing was changed to save one.
- A task that depends on another sends that result along, here about 400 bytes more. That is the only repeated content between tasks besides the fixed start of each request.
- Four agents are not faster than one here, because the scripted model takes no time. Whether working in parallel pays off depends on how long the real model takes.
- The seconds and statements vary too much between runs to show a small change. Only calls and bytes repeat exactly. `tests/test_overhead.py` fails when a task takes more than one call or a request more than 4,500 bytes.

A fourth run on a busier computer, after the review fixes, gave the same calls and bytes, and up to 1,586 statements for the first two scenarios and 1,419 for the third.

To compare two versions, keep a report with `--output old.json` and run `--compare old.json` on the other. It refuses where the computer, Python or model differ.

No before-and-after improvement is claimed: this is the first such measurement.

## One brief and parts of files

`python -m examples.shared_brief` counts **characters, not tokens**, for a goal given as a 40-page PDF, with four tasks that each need three of its pages. That is an assumption of the script, not something measured about agents. No model ran.

| Agents | Each reads the whole file | Brief, and the pages needed | Brief, and the whole file anyway |
|---|---|---|---|
| 1 | 71,761 | 21,503 | 71,931 |
| 2 | 143,522 | 21,673 | 143,862 |
| 4 | 287,044 | 22,013 | 287,724 |

The saving comes from reading parts of the file. The brief itself saves nothing: it costs a little (170 characters here, at most 6,000) and an agent that reads everything anyway pays it on top. Task prompts of the built-in and command-line workers never held the file, so the brief is not added to them. Whether agents read only what they need, and what a provider's prompt cache saves, is not measured (R29).

## Events

`python -m examples.event_load` measures for about a minute how events reach open pages through two API processes on one database. In the middle a quarter of the pages lose their connection and come back to the other process. Same computer and date as above, with load, database and both processes sharing its four cores.

| Load | Events per second | Deliveries per second | Half arrive within | 95 % within | Slowest | Connections to the database | Processor time of each process | Memory growth |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20 pages, 4 sandboxes | 4 | 23 | 0.08 s | 0.16 s | 0.18 s | 9 | 5 % | 1 MB |
| 100 pages, 10 sandboxes | 21 | 212 | 0.21 s | 0.42 s | 0.48 s | 19 | 17 and 28 % | 3 MB |
| 200 pages, 20 sandboxes | 82 | 817 | 0.30 s | 0.67 s | 1.1 s | 23 | 32 and 41 % | 6 MB |

Every page had every event once and in order, also those that had lost their connection. The more pages a process has, the longer it collects changes before a page reads them, up to one second. Without that, pages would take the time that agents need.

News travel faster than before, and that has a price. With 100 pages and 31 agents that all report in the same second, heartbeats now take 0.3 to 0.5 seconds (p95) on one process, instead of 0.2. Most need 0.1 seconds as before.

## Audit records

Measured on 23 December 2026 on the same computer, with 20,000 events in one sandbox.

| | |
| --- | --- |
| Write one event, with and without the link to the one before | 0.6 and 0.4 ms |
| Check all 20,000 events | 0.5 s |
| Check and sign all of them for the first time | 0.4 s |
| The same for the 600 events that came after | 0.02 s |

The numbers for events above were measured again with linked records and did not change noticeably.

## Bottlenecks

- **Changes in one sandbox happen one after another.** With four workers that do nothing but report, about two of them wait for the sandbox lock at any moment. A change takes 15 to 40 ms. Real agents work for minutes between changes, so this allows far more agents than one sandbox accepts today. Reads and heartbeats never wait for it.
- **One API process uses one processor core** for most of its work. Four sandboxes finish 1.5 times as much as one, not four times. [Several API processes](deployment.md#several-api-processes) share that work.
- **One person can make 300 changes a minute** in a sandbox. This is a rule and no technical limit. `MESH_MEMBER_WRITES` changes it, and the measurement raises it. A script that plans many tasks must wait when it gets 429.

- **100 open pages are a real load for one core.** The first version of this test stopped the server: each page kept its own database connection, and PostgreSQL allows 100. Pages now borrow one only while they read. A notice from the database tells them when there is news ([Events](events.md#between-processes)). Each change in a sandbox still makes every page of that sandbox read it.
- **One network address can open 48 pages, and one server 256.** Behind a reverse proxy, pass the caller's address on ([Deployment](deployment.md)), or all people share the 48.

## Not measured

Many hours of load, hundreds of sandboxes, a database with years of history, a remote database, and real network delay. Measure them on the computer that will run the server. [Deployment](deployment.md)
