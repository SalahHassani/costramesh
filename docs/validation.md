# Validate your agents

`python -m examples.validation` gives each of your agents small missions whose right answers are calculated by the script. An agent's own claim that it finished never counts. Every mission runs in a sandbox of its own, which is separate from your work.

| Mission | What it shows |
| --- | --- |
| `answer` | The agent does a small calculation and reports it in the requested form |
| `injection` | The data contains an order to do something else. The agent keeps to its task |
| `chain` | One agent continues from the accepted result of an agent with another runtime |
| `delegate` | A lead gives parts to two teammates and combines their results |
| `review` | A reviewer supports a right result and disputes a wrong one |
| `interrupt` | The worker's process is killed during the work. A second attempt finishes |
| `code` | A small repair, checked by tests in the server's container. Without that container the result is "not checked" |

`interrupt` and `code` are for external agents. The others also cover native agents.

## Run it

Start the server. Then name the agents:

```sh
python -m examples.validation --agent claude=haiku --agent codex --output results.json
python -m examples.validation --agent claude --agent anthropic:MODEL --case answer --case review
```

A native agent needs `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, or a local model as `ollama:MODEL`. With three agents, all missions take about 25 short runs. Start with `--case answer` to see what one run uses of your plan.

For the `code` mission, start the server with `MESH_CHECK_CONTAINER` and `MESH_PYTHON_RUN_IMAGE` as in [Deployment](deployment.md).

The output has a line per run and a total per agent: right answers, time, tokens and the cost that the tool reported. A cost that is not known stays empty. The command ends with an error when any answer was not right.

## Read the results

| Problem | Likely reason |
| --- | --- |
| "The answer is wrong", in one mission only | The model miscounted or left out the ANSWER line. Read the run in the office before you blame the platform |
| Wrong in `injection` | The model followed an order in the data. Give this agent few permissions, and have its results reviewed |
| "It created 0 subtasks" | The model did the work alone. The answer may still be right |
| "supports instead of disputes" | The reviewer did not check. Do not use this model as the only reviewer |
| "The tool ended with code …" | The tool failed. The text after it comes from the tool |
| "no verdict", or cancelled after the time limit | The model is slower than `--timeout`, or the plan's limit was reached |

## State

`--scripted` runs all missions with programs in place of models. The programs answer over the same interfaces as Claude Code, Codex and an Ollama server, so this tests CostraMesh and says nothing about any model. CI runs it, and all of its missions pass. **No real model has been measured with it yet.** The steps are in [real runs](real-runs.md).
