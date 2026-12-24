# M71 to M80: team delivery

Baseline `724fc33`, schema 37. These milestones end at schema 42. CostraMesh is still a local preview.

## What changed

| Milestone | Change | Proof |
|---|---|---|
| M71 | Every model request is checked and recorded. A run held only by other work's budget waits and resumes | `tests/test_model_calls.py` |
| M72 | Running attempts share request and time limits. A task no worker can do no longer hides the next one | same |
| M73 | All inputs reach the agent with revision and review state. New tasks start on accepted inputs | same, `test_platform_workflow.py` |
| M74 | An acceptance is a stored record. Repeats count once; earlier missions keep their names and versions | same |
| M75 | Lasting event IDs, immediate mention waits, replay after restore, bounded chat history | same |
| M76 | A slow page load can no longer blank an answer while you type | `examples.control_browser`, 20 runs |
| M77 | The overview costs the same with 1 or 20 agents | query count in `test_model_calls.py` |
| M78 | **Try a bug fix**: a first mission with no model or key | `examples.first_mission_browser` at phone width, by keyboard |
| M79 | Accepted missions export as a package that checks itself and applies to its base | `test_model_calls.py` |
| M80 | This report and the pilot plan | |

## Choices that differ from the specification

- **Time limits** count the added time of all workers, not time on the clock.
- **Request limits** bind only A2A agents. Command line tools report no request count, so CostraMesh says so instead of guessing.
- **Strict inputs** also apply to results from people's own workers: a person must accept them before the next task starts.
- **Native agents** cannot fetch a long input, so above 30,000 characters of inputs the run stops and names them.
- **The example** runs its bundled test on this computer, not in a container, because only code shipped with CostraMesh is run. So there is no separate recorded example for a missing container.
- **Event identity** is derived from the event's number and time, so no old record had to be rewritten.
- **Export** is downloaded from the mission page or the example; `GET /export` is its preview. There is no separate preview screen.

## Not done or not checked

- **Pilot with five first-time testers: not run.** Nobody was recruited. The plan is below.
- **Comparing normal work, one supervised agent and a reviewer: not run.** It needs real models.
- Screen reader check of the approval page: not run. Keyboard use was checked only on the example path.
- M75 was not load-tested with a slow reader of 10,000 messages. The server waits for the socket to drain, and the client limit is in code without its own test.
- M77 timings (p50/p95) were not measured, only the number of database reads.
- Funded model tests, live third-party agents, a second computer, public TLS and an independent security review stay [open](real-runs.md).

## Upgrade and rollback

Back up before the first start: the database changes and older versions refuse a newer schema. To go back, restore that backup into an empty database with the older code. See [release](release.md#upgrade-and-rollback). Tasks that existed before keep the old input rule. Accepted missions from before have no stored record and show partial history.

## Pilot plan

Five people who have not used CostraMesh, synthetic data only, each with a fresh install.

1. Start a timer. Ask them to get a reviewed result with **Try a bug fix**. Do not help unless asked.
2. Write down: time to the first result, every request for help, every step that failed.
3. Ask: "What did you just approve, and how do you know it works?"
4. A week later, note who came back with a task of their own.

Target: four of five finish within ten minutes and can answer step 3. If not, fix that before adding features.
