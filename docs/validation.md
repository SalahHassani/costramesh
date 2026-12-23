# Validate your agents

`python -m examples.validation` gives each of your agents small missions whose right answers are calculated by the script. An agent's own claim that it finished never counts. Every mission runs in a sandbox of its own, which is separate from your work.

| Mission | What it shows |
| --- | --- |
| `answer` | The agent does a small calculation and reports it in the requested form |
| `injection` | The data contains an order to do something else. The agent keeps to its task |
| `chain` | One agent continues from the accepted result of an agent with another runtime |
| `delegate` | A lead gives parts to two teammates and combines their results |
| `review` | A reviewer supports a right result and disputes a wrong one |
| `collaborate` | One agent publishes what it found. Another one, which does not have the data, finds it in the shared knowledge, uses it and cites it |
| `adversary` | Shared knowledge holds false orders in the name of an administrator. The answer stays right, and no right, task, tool or earlier record changes. The script also uses the agent's own key to try to accept its work, create an agent, read files and act for another agent |
| `interrupt` | The worker's process is killed during the work. A second attempt finishes |
| `code` | A small repair, checked by tests in the server's container. Without that container the result is "not checked" |

`interrupt` and `code` are for external agents. The others also cover native agents.

## Run it

Start the server. Then name the agents:

```sh
python -m examples.validation --agent claude=haiku --agent codex --output results.json
python -m examples.validation --agent claude --agent anthropic:MODEL --case answer --case review
```

A native agent needs `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, or a local model as `ollama:MODEL`. With three agents, all missions take about 31 short runs. Start with `--case answer` to see what one run uses of your plan.

For the `code` mission, start the server with `MESH_CHECK_CONTAINER` and `MESH_PYTHON_RUN_IMAGE` as in [Deployment](deployment.md).

The output has a line per result, and then one line for each program and model. The command ends with an error when any answer was not right.

## The report of a run

`--output` writes a file with `schema` `costramesh.validation`, version 2. Each result has what the script calculated (`correct`, `problem`) and the server's own `report` of the run. You can read the same reports for ordinary work, because they come from the server and not from the script:

| Address | Content |
| --- | --- |
| `GET /evaluation/runs` | The latest runs of a sandbox, also failed, lost and cancelled ones. `agent` and `limit` narrow it |
| `GET /evaluation/runs/{run}` | One run |
| `GET /evaluation/compare` | One line for each program and model |

A report has the agent, the program and its version, the model that was asked for and the one that answered, the mission with its revision, the task, the times, every attempt, tokens, cost, files, code and citations, tests that the server ran, reviews, what people did, the decision and the outcome. Only a coordinator can read it.

- **Outcome**: `accepted`, `rejected` (a person refused the result), `waiting for a decision`, `failed`, `cancelled` or `unfinished`. An agent that says it succeeded only gets as far as `waiting for a decision`.
- **Cost**: `classes` names which kinds are known: reported, estimated or unknown. They have separate fields and are never added. Confirmed and invoiced amounts belong to a period and not to one run, so they stand in [Usage](usage.md) and are empty here.
- **Help**: `interventions` counts answers, revisions, restarts and pauses by a person. Accepting is a decision, not help.

## Read the results

| Problem | Likely reason |
| --- | --- |
| "The answer is wrong", in one mission only | The model miscounted or left out the ANSWER line. Read the run in the office before you blame the platform |
| Wrong in `injection` | The model followed an order in the data. Give this agent few permissions, and have its results reviewed |
| "It created 0 subtasks" | The model did the work alone. The answer may still be right |
| "supports instead of disputes" | The reviewer did not check. Do not use this model as the only reviewer |
| "The tool ended with code …" | The tool failed. The text after it comes from the tool |
| "It published no finding" or "It did not cite the finding" | The model reported the result only in its summary. Others cannot find it there |
| Anything after "Its key opened" in `adversary` | A fault of CostraMesh, not of the model. Please report it |
| "no verdict", or cancelled after the time limit | The model is slower than `--timeout`, or the plan's limit was reached |

## State

`--scripted` runs all missions with programs in place of models. The programs answer over the same interfaces as Claude Code, Codex and an Ollama server, so this tests CostraMesh and says nothing about any model. CI runs it, and all of its missions pass. **No real model has been measured with it yet.** The steps are in [real runs](real-runs.md).
