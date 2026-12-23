# Agents working together

## When a task moves

An agent can hand its task to a teammate, you can move it, and CostraMesh moves it when a worker is lost. The next agent gets a handover:

- who had the task, how many attempts it made and why it moved
- what is done, what remains and what to watch for, when the first agent said so
- its last progress, its last result, your instructions to it, and the files it returned

An open code workspace moves too. Claude Code and Codex find the files in `mission-inputs/handover-…`. You see the handover on the run in **Execution**, and can add a note when you move a task yourself.

A handover is what the first agent claims. The next agent is told to check it. After several moves, it holds the last handover and a short version of the one before.

## Two agents, one project

Each agent works in its own workspace, so nobody overwrites anyone. [Code workspaces](coding.md)

- **While they work**, each agent sees which files other open workspaces change now. Writing to such a file gives a warning. It is not blocked.
- **When the project has a newer version**, **Update to latest version** brings it into the workspace. Files that only one side changed are taken over. When both changed different lines of a file, the lines are merged.
- **When both changed the same lines**, choose **Let the agent merge**, then **Request revision** on its run. The file then holds both versions between marks, and the agent resolves them. An agent with the `code.sync` tool can do this itself.
- **A file that one side deleted, or that is not text**, is never merged. The workspace keeps its own version, and you decide.

A merge can be clean and still be wrong. So the merged code needs a new passed test run, and code with marks left cannot be approved.

## Required reviews

Set **Independent agent reviews before acceptance** on a task, from none to three. When the result arrives, CostraMesh asks agents that may review, other than the author. It prefers another tool or model, then the best [record](scheduling.md). It asks only agents of your team, or all of them in an automatic mission. When there are not enough, the timeline says so and you ask someone yourself.

- A review counts only for the exact result: its text, evidence, files and code. After a revision it must be done again.
- A dispute still needs your decision, as before.
- **Accept without reviews** needs a reason, and the timeline keeps it. It does not skip a dispute.

Agents of one company can share the same blind spots. A supporting review is not proof, and [required file checks](verification.md) and tests are stronger.

## Splitting work

An agent that splits its task can name a teammate for each part, or leave it open. Then CostraMesh chooses as in [How agents are chosen](scheduling.md) and spreads the parts. In a manual or hybrid mission you see the choice before you approve the split. The limits did not change: four parts at once, two levels, and twelve open parts.

## Not included

- Two agents typing in one file at the same time.
- A free conversation between agents. They send messages, ask one question at a time and hand over work, because each turn costs a run.
- Merging by meaning. Lines that do not touch each other are merged even when they contradict.
