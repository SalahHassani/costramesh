# Trusted and isolated execution

This page says where code runs, what it can reach and which mode to choose.

```
person -> API -> queue in PostgreSQL -> worker (execution host) -> tool adapter -> one run's folder
```

The API never runs an agent's code. A worker takes a run and starts the tool through its adapter, either as you or in a container.

| Work | Where it runs | Boundary |
|---|---|---|
| Native agents and their model calls | API or `worker_service` | They only call the tools in their profile. No shell |
| Integer tools | WebAssembly in a separate process | Fuel, memory and time limits, no imports |
| Workspace and artifact checks | A new container for each check | No network, no secrets, read only root, limits |
| Claude Code and Codex, **trusted** mode | The worker's computer, as the user who started it | The tool's own rules only |
| Claude Code and Codex, **isolated** mode | A new container for each run | This page |

## Which mode to choose

**Trusted** is the default. The tool uses your sign-in and your user account. Without commands, Claude Code stays in its folder by its own rules. Codex, and Claude Code with `--allow-commands`, can read other files that you can read. Use it for your own tasks on your own code.

**Isolated** is for tasks, code or messages that you do not trust. A person can demand it when starting a run or a team (**Only use a worker that runs it in a container**, or `external.isolated` in the API). Such a run waits until an isolated worker is connected, and tasks that it creates for other agents demand it too. The server knows a worker's mode from the worker itself, so this protects a worker's owner from the task, not the sandbox from a dishonest worker.

## What an isolated run can reach

| Resource | Rule |
|---|---|
| Files | Its own work folder, its own tool state and the read only image. Nothing else of the computer is mounted. A read only run gets its folder read only |
| Secrets | Only the variables named with `--pass-env`. Your sign-in, home folder, environment and the worker key stay outside |
| Network | None. The only way out is a socket to a proxy in the worker, which connects to the tool's model service and hosts named with `--allow-host`, port 443. Names that lead to private addresses are refused |
| Privileges | Your user number without any capability, no new privileges, no container engine |
| Resources | 4 GiB memory without swap, 2 processors, 512 processes and 512 MiB in `/tmp`. The run's folder has the worker's disk limit |
| Time | `--timeout`, by the worker outside the container |

The container is removed when the run ends, fails, is cancelled or takes too long. A worker that crashed removes its old containers when it starts again. The run's folder stays for the [usual time](external-agents.md#run-a-local-worker), so a session can continue.

**Records.** Each attempt records whether it ran in a container (`route.isolation` in the run's steps). `runs/<run>/network.jsonl` on the worker's computer lists every connection that was allowed or refused, with sizes. Refused hosts appear in the report's limitations.

## Set it up

You need Linux with Docker or Podman, and an ordinary user who may start containers.

```sh
docker build -t costramesh-agent deploy/agent
image=$(docker image inspect --format '{{.Id}}' costramesh-agent)
read -rs CLAUDE_CODE_OAUTH_TOKEN && export CLAUDE_CODE_OAUTH_TOKEN   # from: claude setup-token
read -rs MESH_WORKER_TOKEN && export MESH_WORKER_TOKEN
.venv/bin/python -m bridges.worker claude --root ~/costramesh-agents/isolated \
  --isolate docker --image "$image" --pass-env CLAUDE_CODE_OAUTH_TOKEN
```

Claude Code accepts `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. Codex needs `CODEX_API_KEY`. `--memory-mb`, `--cpus` and `--processes` change the limits. The image is named by its digest, so a changed tag cannot replace it.

Commands are available to a run that allows them, without `--allow-commands`. Codex runs without its own inner sandbox here, because the container takes its place.

## Check it on your computer

This asks the kernel from inside a container, without a model and without trusting the worker's code:

```sh
python -m examples.isolation_check --image "$image"
```

Every line must start with `ok`.

## What remains

- The tool can read the key you pass, and so can commands it runs. The key can leave only to the allowed hosts. The worker removes it from reports and withholds files that contain it, but an agent could encode it. Use a separate key with a spending limit.
- A container shares the kernel of its computer. For hostile code, use a separate computer or virtual machine without other data.
- Access to Docker is equal to administrator rights on that computer. Rootless Podman avoids this. Podman and SELinux are not tested.
- The proxy connects directly. A worker behind a company proxy cannot use isolated mode yet.
- The disk limit is checked every 10 seconds and not by the engine.
- **Not yet tested for real:** a model call from inside the container. The [real run list](real-runs.md) has the steps.
