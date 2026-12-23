# Mission templates and results that must prove something

**Preview.** Checked with scripted agents. Whether the built-in templates lead real models to good work is still to be measured: [steps](real-runs.md).

## Use a template

Open **Mission**, then **Mission templates**. Choose one, fill in its blanks, and say who has each role. **Show the mission** lists every task with its full text. **Create these tasks** makes the whole mission, or nothing when one part does not fit. No agent starts. You start them in **Execution**, one by one or as a team.

| Built in | What it makes |
| --- | --- |
| Change a program | A plan, then code with passed tests and one independent review |
| Fix a bug | The cause first, then a fix with a test, passed tests and one independent review |
| Answer a question with sources | Two separate searches, one of them for doubts, then a brief that cites at least two findings and one independent review |
| Write a document | An outline, then a Markdown file and one independent review. Needs an agent that returns files, such as Claude Code or Codex |

- **Decide later** leaves a role open. Its tasks then carry the role's instructions, and **Start a team** chooses the agent.
- For code, choose a project and a test command. CostraMesh opens the workspace when the role has an agent. When several code tasks build on each other, bring a later workspace up to date after you approve an earlier one.
- **A new mission** needs all earlier tasks finished or cancelled. **More tasks in the current mission** keeps the objective. When a task name is taken, the new tasks get names such as `r2-fix`.
- The built-in templates ask for reviews, so at least one more agent needs the right to review. Without one, the timeline says so.

## What a template cannot do

A template never gives an agent a permission. When a role needs one that the agent lacks, nothing is created and the message names it. A template never starts an agent, contacts a model or sets a budget. Your answers are put in as plain text and are not searched for more blanks.

A template from somebody else is text that your agents will follow. Read it with **Show the mission** before you create the tasks.

## Make your own

Open **Make a template**. **Fill in from this mission** turns chosen tasks of the current mission into a template, without results, files or agents. You can also open an exported file. Put `{{name}}` where the text changes, and list each name under `blanks` with a label.

Saving again makes a new version. Older versions stay, and a mission says in its timeline which version made it. Templates belong to one sandbox. **Export** gives a file for another one.

A template has up to 25 tasks, 8 roles and 12 blanks. A sandbox has up to 50 templates.

## What a result must have

An agent that says "done" proves nothing. A task can name what the server checks before a person can accept the result. You set this in the task editor or in a template.

| Requirement | What counts |
| --- | --- |
| Files | A returned file, or a file changed in the workspace, whose name fits, such as `*.md` |
| Passed tests | A passed run of exactly the submitted code. One later edit needs a new run |
| Cited findings | Different current findings that the result cites |
| Independent reviews | [Reviews of this exact result](collaboration.md#required-reviews) |
| A second person | A coordinator other than the person who started the run |

The agent sees these requirements. When the result arrives, the run shows each one as found or missing. **Request revision** sends it back. **Accept with gaps** needs a reason, and the timeline keeps the reason with what was missing. Nobody can skip the second person. If you work alone, do not ask for one.

The checks say that something is there, not that it is good. That is still your decision.

A task with requirements cannot be reported as finished by a worker without a run, or by an isolated tool. A person who claims such a task and finishes it by hand is recorded with the requirements that nobody checked.

## For programs

| Request | What it does |
| --- | --- |
| `GET /templates`, `GET /templates/{key}?version=` | List, or read one version |
| `PUT /templates/{key}` | Save the next version. Send the version you edited, or 0 for a new one |
| `POST /templates/draft` | Turn tasks of the current mission into a template, without saving it |
| `POST /templates/{key}/preview` | The mission that these answers make. Nothing is saved |
| `POST /templates/{key}/start` | Create it. The same `key` in the body never creates it twice |

`PUT /plan/tasks` takes `contract` with `output`, `files`, `tests`, `evidence` and `second_person`. `GET /runtime/runs/{id}` returns the state of each requirement.
