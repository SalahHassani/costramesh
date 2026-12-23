# Runs and tests left to a person

These need model credits, a second computer or a public address, so they have not been done. The code behind them is written and tested with scripted tools. Until its run is done, treat each item as **not yet tested for real**. Note the date and version here after a run.

## 1. Isolated agent with a real model (M47)

Uses a little of your plan. Needs Linux with Docker.

1. Build the image and start an isolated worker as in [Set it up](isolation.md#set-it-up). The worker prints `signed in` and `Connected as`.
2. In the office, start a run for a small task, such as "Write a haiku into poem.md", with **Only use a worker that runs it in a container**.
3. Expect a result with `poem.md`. `network.jsonl` in the run's folder should list only `api.anthropic.com` as allowed.
4. If the tool cannot connect, look for refused hosts in the same file. Add one with `--allow-host` only if the tool needs it.
5. Repeat with `codex` and `CODEX_API_KEY`. Whether Codex follows the proxy setting is not confirmed by its documentation.

## 2. Limits and costs with real tools (M49)

Uses a few cents or a little of your plan.

1. In **Usage**, set a mission limit of 0.02 US dollars. Start a small Claude Code task.
2. Expect that Claude Code stops itself or that the next run is paused with "The usage limit of this mission is reached".
3. Remove the limit. Run one task with `codex --model NAME`, with that name in `MESH_MODEL_PRICES`. Expect an estimated cost and no reported cost.
4. After a day, add the figure from the provider's console under **Provider figures** and compare it with the records of the same days. Other uses of the same key are part of the provider's figure.

## 3. A worker on a second computer (M51)

Needs a second computer and a server that it reaches over HTTPS or a private tunnel. The first two steps use a little of your plan.

1. Start a worker on the second computer and give it a task that takes a few minutes. Turn its network off for two minutes. Expect that its tool stops, and the run waits with "The worker stopped responding."
2. Turn the network on again. Expect that the same worker takes the run as attempt 2 and finishes it.
3. Copy the worker's folder to the first computer and start a worker there with the same key. Expect that the one on the second computer ends with "Another worker took over this identity".
4. In **Activity**, check that each step above has an entry with its reason.

## 4. All missions with real agents (M53)

Uses about 25 short runs of your plan for three agents. [Validate your agents](validation.md) explains the output.

1. Start the server and run `python -m examples.validation --agent claude=haiku --case answer`. Expect one line with "right". Look at the tokens to estimate the rest.
2. Run all missions with the agents you use, and add `--output results.json`.
3. Repeat once. A model that is right only sometimes shows here.
4. Copy the table of totals into `docs/validation.md`, with the versions of the tools and models.
