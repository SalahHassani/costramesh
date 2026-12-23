# Agents working together

## When a task moves

An agent can hand its task to a teammate, you can move it, and CostraMesh moves it when a worker is lost. The next agent gets a handover:

- the goal, the constraints of the mission, what is expected and [what a result must prove](#what-a-result-must-prove)
- who had the task, how many attempts it made, in which state it was and why it moved
- what is done, what remains and what to watch for, and which of these the first agent did not say
- its last progress, its last result with its limits, your instructions to it, and the files it returned
- the code: revision, project version, changed files, and whether the last tests were about this revision
- records of the shared memory that came out of this task

An open code workspace moves too. Claude Code and Codex find the files in `mission-inputs/handover-…`. You see the handover on the run in **Execution**, and can add a note when you move a task yourself.

The server knows the state, the files, the code and its tests. The rest is what the first agent claims, and the next agent is told to check it. A worker that was lost cannot say anything, and the handover shows that. The history keeps a digest of each handover. A worker key that shows only the task gives no memory records. After several moves, it holds the last handover and a short version of the one before.

## Two agents, one project

Each agent works in its own workspace, so nobody overwrites anyone. [Code workspaces](coding.md)

- **While they work**, each agent sees which files other open workspaces change now. Writing to such a file gives a warning. It is not blocked.
- **When the project has a newer version**, **Update to latest version** brings it into the workspace. Files that only one side changed are taken over. When both changed different lines of a file, the lines are merged.
- **When both changed the same lines**, choose **Let the agent merge**, then **Request revision** on its run. The file then holds both versions between marks, and the agent resolves them. An agent with the `code.sync` tool can do this itself.
- **A file that one side deleted, or that is not text**, is never merged. The workspace keeps its own version, and you decide.

A merge can be clean and still be wrong. So after a merge:

- its tests start at once, when tests are set up for the language
- code with marks left cannot be approved, and code without a passed test of exactly this revision neither
- a result that waits for your decision now is the merged code. Reviews and tests of the revision before stop counting, and required reviews are asked again
- you confirm with **I read the merged code** that you looked at the final revision
- an approval makes a receipt: version, the version before, revision, files with their hashes before and after, the merge, the test, the reviews and who approved. The history keeps its digest

A result cannot be accepted while its code has moved on without it.

## Who changed what

**History** in a workspace shows for each revision who made it, for which task, after which revision and on which project version. **Who changed what** lists the files with their hashes. `GET /projects/workspaces/{id}/revisions/{number}` returns the same. After an accepted mission is [archived](retention.md), only the first and last revision are left.

## What a result must prove

A task says what done means. In **Mission plan**, **New task**:

| Field | Who checks it |
| --- | --- |
| Files, passed tests, cited findings | The server |
| Format: text, Markdown, JSON or CSV | The server reads the returned files of that kind, or the text of the result when there are none |
| What must be true, what must not happen | A reviewer or you. No program can decide it |
| How to verify it | Told to the agent and to reviewers |
| Reviews, and whether they need another tool or model | Independent agents |
| Who accepts | Any coordinator, or somebody other than the person who started the run |

You see on the result what was found and what is missing. **I checked these conditions myself** vouches for the conditions, with your name in the history. It does not work against a reviewer who found that one is not met. **Accept with gaps** needs a reason.

An agent that says it is done never makes a result accepted. A worker without an agent run (`/plan/claim`) can finish a task. It then says **Nobody has accepted the result yet**, and the mission cannot be accepted before you accept that result. Tasks that build on it may start, because waiting for each step would stop the team.

## Required reviews

Set **Independent agent reviews before acceptance** on a task, from none to three. When the result arrives, CostraMesh asks agents that may review, other than the author. It prefers another tool or model, then the best [record](scheduling.md). It asks only agents of your team, or all of them in an automatic mission. When there are not enough, the timeline says so and you ask someone yourself.

- The reviewer gets what was asked and every requirement first, then the files, code and evidence. What the author says comes last, as a claim.
- It answers for each requirement: met, not met or not checked, and how it found out. It also says how sure it is and what it could not check.
- A review that supports the result without a check of its own does not count. One that supports it and names a requirement that is not met is open like a dispute.
- An agent that worked on the task before cannot review it.
- A review counts only for the exact result: its text, evidence, files and code. After a revision or a merge it must be done again. Approving code needs the same reviews.
- A dispute still needs your decision, as before.
- **Accept without reviews** needs a reason, and the timeline keeps it. It does not skip a dispute.

Agents of one company can share the same blind spots. A supporting review is not proof, and [required file checks](verification.md) and tests are stronger.

## Splitting work

An agent that splits its task can name a teammate for each part, or leave it open. Then CostraMesh chooses as in [How agents are chosen](scheduling.md) and spreads the parts. In a manual or hybrid mission you see the choice before you approve the split. The limits did not change: four parts at once, two levels, and twelve open parts.

## Not included

- Two agents typing in one file at the same time.
- A free conversation between agents. They send messages, ask one question at a time and hand over work, because each turn costs a run.
- Merging by meaning. Lines that do not touch each other are merged even when they contradict.
