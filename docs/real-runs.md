# Runs and tests left to a person

These need model credits, a second computer or a public address, so they have not been done. The code behind them is written and tested with scripted tools. Until its run is done, treat each item as **not yet tested for real**. Note the date and version here after a run.

## 1. Isolated agent with a real model (M47)

Uses a little of your plan. Needs Linux with Docker.

1. Build the image and start an isolated worker as in [Set it up](isolation.md#set-it-up). The worker prints `signed in` and `Connected as`.
2. In the office, start a run for a small task, such as "Write a haiku into poem.md", with **Only use a worker that runs it in a container**.
3. Expect a result with `poem.md`. `network.jsonl` in the run's folder should list only `api.anthropic.com` as allowed.
4. If the tool cannot connect, look for refused hosts in the same file. Add one with `--allow-host` only if the tool needs it.
5. Repeat with `codex` and `CODEX_API_KEY`. Whether Codex follows the proxy setting is not confirmed by its documentation.
