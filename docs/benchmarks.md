# Benchmark missions

`python -m benchmark` runs a mission on a running server, once with a single agent and once with a team, and prints usage and outcome measurements. It uses a disposable room.

```sh
export MESH_LIVE_ALLOW_PAID=1   # hosted providers only
export OPENAI_API_KEY=...       # or ANTHROPIC_API_KEY
python -m benchmark research --provider openai --model MODEL --budget 60000 --output research.json
```

`--budget` is a token ceiling for each variant. Ollama needs no key or payment setting.

| Mission | State |
|---|---|
| A. Research and synthesis (`research`) | Defined, not yet run with a real model |
| B. Software development | Not defined yet. It needs a configured container image |
| C. Multilingual (`multilingual`) | Defined, not yet run with a real model |
| D. Human decision (`human`) | Defined, not yet run with a real model |
| E. Recovery | Covered only by the scripted interruption tests |

A token total is `null` where any step came without a count, and `steps_without_counts` says how many. For measurements without a model, see [what orchestration adds](performance.md#what-orchestration-adds).

The report counts expected facts by text match and accepts submissions automatically. A person must judge quality, citations and unsupported claims. No quality or cost result has been measured yet, so make no claim that teams are cheaper or better.

The comparison of one agent, a reviewed agent and a team, with a blind judge, is [a study of its own](study.md).
