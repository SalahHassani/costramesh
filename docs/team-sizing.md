# How many agents and people

What was measured on how work is queued, and what that means for setting up a team. **No real model ran**, so nothing here says that a team does better than one agent. That needs the [study](study.md) (R26), which is not run.

## Measured

`python -m examples.team_size`, 2027-01-01: 8 independent tasks in one sandbox, each model call replaced by a scripted reply that takes 5 seconds. Linux x86_64, 4 processors, Python 3.12.3, local database.

| Agents | Runs at once, 2 lanes | Seconds, 2 lanes | Runs at once, 8 lanes | Seconds, 8 lanes |
| --- | --- | --- | --- | --- |
| 1 | 2 | 21.4 | 8 | 10.1 |
| 2 | 2 | 21.0 | 8 | 8.9 |
| 4 | 2 | 21.4 | 8 | 8.9 |
| 8 | 2 | 20.9 | 8 | 7.8 |

A **lane** takes one background job at a time. Every row made 8 model calls and sent 13,944 bytes.

- **For agents that run on an API key or Ollama, lanes decide the speed, not the number of agents.** An agent is a set of instructions and permissions, and one agent can have several runs at once. The built-in worker has 2 lanes. Set `MESH_WORKER_LANES` (1 to 8) or run [separate workers](deployment.md#separate-api-and-worker).
- **Lanes do not fill at once.** 8 lanes needed 8 to 10 seconds for work that takes 5: in one busy sandbox a lane often finds it locked and tries again up to a second later. With real calls of tens of seconds this matters little.
- **More agents sent nothing less and needed no fewer reviews.** Each task still waits for a person to accept it: 8 tasks, 8 decisions. The person is the limit long before the server is.
- **Two coordinators pressing at once** started one run and accepted it once.

Claude Code and Codex run on your computer, one task at a time for each worker you start. Their queueing was not measured here.

## Limits

| What | Limit |
| --- | --- |
| Agents owned by one member | 25 |
| Tasks in a sandbox | 200 |
| Runs waiting or running in a sandbox | 100 |
| Changes by one member in a minute | 300 (`MESH_MEMBER_WRITES`) |
| Reads by one member in a minute | 1,200 (`MESH_MEMBER_READS`) |
| Open pages from one network address | 48 |

Load with many open pages and workers is in [performance](performance.md).

## Where to start

These follow from the queueing above and from what the program allows. Whether the results are better with more agents is **not measured**.

- **One person:** one agent. Add a second one when a task needs a check by somebody who did not write it.
- **Independent tasks on an API or a local model:** raise the lanes to the number of calls your provider allows at once. A local model usually does one well.
- **Tasks that depend on each other:** they run one after the other, however many agents or lanes there are.
- **Several people:** give each their own agents. Decide who accepts results, because every coordinator can.

## Not measured

Real models, quality, cost, several people working for hours, agents that write the same files, and more than one sandbox at a time.
