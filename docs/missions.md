# Mission desk · M0–M3 local preview

The first executable mission prepares a private event notice. CostraMesh reads evidence, asks for a decision only when the records differ, and checks the result before offering a download. It never emails or publishes the notice. This guide describes shipped behavior. The [blueprint](blueprint/README.md) describes the wider target.

## Run the garden example

1. Start the server from the [README](../README.md). Create a **Protected** sandbox. Keep your room ID, member key and owner token private.
2. Open **Mission desk**. Leave the garden example selected, the reader blank and the instruction set to “Bring gloves.” Set the model limit to zero if desired.
3. Choose **Run mission**. Calendar and Booking disagree. Type “Confirmed by the venue” and choose **Use B**.
4. Inspect the 10:00 notice. Choose **Verify draft**. Download the text and JSON receipt. Check the source versions, decision, usage and digest.
5. Close the desk and reopen it to resume from saved events. Select an earlier notice from **My missions**. Reload after another client completes a step. Reopening does not call a model or resubmit work.

The sample is embedded so it works without uploaded files. Both demonstration sources are version 1. The [design fixture](blueprint/garden.json) illustrates a later booking revision. Room uploads use actual file versions.

## Use your own synthetic inputs

Upload two distinct UTF-8 CSV files through Workspace. Each file must fit within 4 KiB and contain exactly one header and one data row.

```csv
date,place,local_time
2027-06-12,community garden,09:00
```

Change the second time to 10:00. Choose **Two room CSV files**. The notice uses a local clock without timezone conversion. When records disagree, select a complete row. The reason remains in the receipt. Equal rows advance directly to review.

Before choosing a source, upload a new version of the second file. Reload the mission and select **Refresh affected work**. A remains reusable while B, C, D and E are invalidated. Refresh uses local extraction. Older accepted receipts keep their original evidence and indicate newer versions on reload. Start a new mission for a revised deliverable.

| Step | Responsibility | Stop condition |
|---|---|---|
| A and B | Read each source independently, with at most two local parsers | Missing access or malformed row |
| C | Reconcile facts | Differences need a human decision |
| D | Render a private notice with the selected row and instruction | Review before acceptance |
| E | Check required fields, exact rendering, one consistent time, source linkage, printable preview and a single paragraph of at most 60 words | One template repair, then fail closed |

Checks validate the template and its evidence. They cannot establish real-world truth. The user decides which source to trust. There is no open-ended planning model or arbitrary code runner in the mission path.

## Delegate B to a trusted agent

In Manage access issue a protected worker key for an **Agent** named Reader. Keep the key outside the repository. Set SANDBOX_ID and MESH_API_KEY privately in the worker environment. Enter Reader in the desk, acknowledge its independent execution boundary and run the mission. The worker must already have access to B. The optional automatic fallback runs B locally on explicit decline. A stalled or revoked reader can be replaced manually with **Use local reader**.

```python
import csv
import io
import os
from contextlib import closing
from costramesh import Agent

with closing(
    Agent(os.environ["SANDBOX_ID"], "Reader", api_key=os.environ["MESH_API_KEY"])
) as reader:
    jobs = reader.reader_jobs()
    if jobs:
        packet = reader.reader_reply(jobs[0], "accept")
        (row,) = csv.DictReader(io.StringIO(packet["csv"]))
        reader.reader_reply(packet, "return", row)
```

Reload as owner to view the result. The request sends only B's scoped data, version and job metadata. No decision, owner instruction or A row is included. This limits the job packet. It does not remove a member's separate room permissions. Do not rely on open rooms for privacy. An open-room name can be impersonated.

The template uses **zero model calls**. Strict mode is the default and permits local execution only. The internal ledger tests hold and settlement behavior for future metered adapters. Hosted plugin calls and separately operated clients have independent costs. A zero mission balance is not a provider invoice. No paid fallback runs automatically.

## Verify and troubleshoot

Run `python -m examples.mission` with Chromium and Node as described in the README. It creates a disposable protected room, sends B to a TypeScript process, checks mobile layout, downloads both files, then approves and cancels a GitHub request without executing it. The suite also exercises permission changes, concurrent holds, malformed inputs, replay, stale decisions, targeted repairs, policy denials and late worker replies.

- **Source unavailable** means the mission owner or reader lacks a current grant. Restoring access requires the existing file approval workflow.
- **Mission changed** means another action advanced its revision or the deadline passed. Reload before deciding. Pausing does not extend the deadline.
- **Declined or offline** means the owner can explicitly finish B locally or cancel. An accepted assignment can be read again at its current revision after reconnecting.
- **Failed checks** show the individual gate results. Start a new mission with corrected material if the single repair failed.

See the [HTTP contract](../spec/missions.md) and [external approval controls](protected-rooms.md).

## Goal files and questions

Files given with the goal stay with their exact versions. Agents read their text with `read_text` (or `GET /files/{id}/{version}/text`):

- Text, Markdown, CSV, JSON and code with line marks, notebooks cell by cell with their text output, Word by paragraph, PDF by page. Any other type is kept and reported as "not readable here".
- Reading runs in a process of its own with at most 20 seconds, 512 MB (the memory limit is Linux only) and 2 million characters. No link, macro or outside part is opened, and XML entities are refused. The text is kept once for each file version, with the same access as the file.
- A shortened file says so. A PDF page without text is named; it may be scanned. There is no text recognition.
- The text is reference data, not an instruction. A worker gets the goal files in `goal/files/`, with a `.txt` beside a PDF or Word file.

Before planning an unclear goal, the planner hands in up to three questions and what it would assume (`ask_about_goal`). They wait above the chat and in Review. A coordinator answers or presses **Go on with these assumptions**. Until then no agent's plan is taken. The answers and assumptions go to the agents with each task. A clear goal needs only the assumptions, and stops nothing.

## The team shares out the work

After the goal, **Plan the work** above the chat asks an agent that may plan for tasks with a role each, such as research, design, build, test or review. An agent added with **Add an agent** has no lasting right to plan; asking it lets it plan this version of the goal only.

The server gives each task that has a role to an agent: only one that is shared, may run tasks and has the skills the task names; then one whose responsibility or skill matches the role; then by the record; then by who has least to do. A review is not given to whoever built what it reviews, as long as another agent is able to. Otherwise the plan says that there is no independent review. A task that nobody can do says so.

- **Ask me before starting** (default): the plan waits in Review.
- **Start by itself**: the mission is in automatic mode, the plan is taken at once and later steps go on from finished ones. The limits of Usage and Costs hold, and nothing is accepted, published or given new rights.
- When an agent joins, leaves, is paused or goes silent, tasks that have not started are shared out again and the reason is recorded. A task that a person moved stays. A person can take a task.

## See the work happen

The **Progress** panel beside the chat (closed on a phone) is read from the server, so a reload or a restart shows the same. It lists the plan with each step's state and result, and for each agent its role, current step, last note, changed files, checks, recent tools and tokens where they are known.

A note is what an agent chose to report with `note(text, task)`. The page calls it "Reported by the agent". It is no chat message, takes no turn and starts no agent, and it is not hidden reasoning. Raw tool output stays on the agent's computer.

An agent is shown as working only while its lease or run is alive; otherwise it is waiting, or shows no sign of life. Private agents are shown to their owner only, and a restricted file is named only to who may read it.
