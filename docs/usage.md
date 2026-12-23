# Usage, cost and limits

CostraMesh writes one record for each attempt of an agent, before the attempt starts. Failed, stopped and cancelled attempts count too. The office shows everything under **Usage and Costs**.

## Where an amount comes from

| Kind | Source | Use it for |
|---|---|---|
| Reported | The tool's own figure. Claude Code calculates it at list prices, also on a subscription | Comparing work |
| Estimated | CostraMesh, from tokens and your price list, when the tool gave no figure | Codex and native agents |
| Confirmed | A person, from the provider's console | Checking the two above |
| Invoiced | A person, from an invoice | What was really paid |
| Unknown | Nobody. **Attempts without a cost** have tokens only. **Attempts without a usage report** ended silently or are still running | Knowing what the other numbers miss |

The kinds are never added together, and no estimate is shown as an invoice. A provider figure stands beside what the records show for the same days (UTC).

For estimates, give the API and worker services a price list in US dollars for a million tokens. Look the prices up at your provider. Without a `cached_input` price, cached tokens cost the full input price.

```sh
export MESH_MODEL_PRICES='{"MODEL-NAME": {"input": 1.0, "cached_input": 0.1, "output": 5.0}}'
```

Start a Codex worker with `--model`, because Codex does not report which model it used.

## Budgets

| Budget | Counts |
|---|---|
| Mission | All agents of the sandbox, native and external |
| Agent | One agent on all its workers |
| Worker | One worker program. Its runs stay available to other workers |
| Task | One task, in every run of it |
| Provider | Everything that one provider bills: `anthropic` with Claude Code, `openai` with Codex, `ollama`, `a2a`, `acp` or `mcp` |

An attempt must fit into every budget above it. A budget can have tokens, US dollars, seconds of work, attempts and remote requests, in any combination. Dollars count reported and estimated amounts, and `GET /usage/spending` shows the two apart. An attempt with an unknown cost adds nothing to the dollars, so give such agents a limit in seconds, attempts or requests.

The mission timeline shows one warning at the percentage you choose (80 by default) and one message when a budget is used up. After that no new attempt starts. The run of an external agent is paused, and you resume it after raising the limit. The run of a native agent fails with the reason, and you can retry it.

### Reservations

Before an attempt starts, CostraMesh holds what it may need, in all its budgets at once:

1. It estimates the need. For a native model call this is the upper limit of its tokens. For other agents it is what nine of ten of the last 20 attempts stayed below. An agent with fewer than three attempts gets a guess of 50,000 tokens and 5 dollars, or of the tokens at your list price. `MESH_ATTEMPT_TOKENS` and `MESH_ATTEMPT_USD` change the guess.
2. It takes the budgets, subtracts what was used and what running attempts hold, and compares.
3. It stores the reservation in the same transaction that starts the attempt. Two agents cannot get the same remainder, also when they ask at the same moment.
4. It replaces the reservation with the real usage when that arrives. What was not needed is free again.

If the rest of a budget is held by work in progress, the run stays in the queue and starts when something is free. If the budget cannot cover the estimate at all, the run is paused with that reason. A guess never stops a run. It only takes the rest of the budget.

Claude Code stops itself at an amount. It gets three times what its earlier attempts needed, at least the guess, and exactly that amount is held.

| State of an attempt | Meaning |
|---|---|
| `held` | It runs, or its outcome at the provider is not known yet |
| `settled` | Its usage is known |
| `unknown` | It ended and nobody reported its usage. A late report settles it |
| `released` | Nothing was sent, for example because the provider refused the request |

`GET /usage/attempts` lists all of them with the estimate, where it came from, and the result. They are in the database, so a restart changes nothing.

### Agents that cannot tell their cost

The cost of an attempt is unknown when its tool reports none and your price list does not have its model. `PUT /usage/policy` says what happens then, for the sandbox or for one `agent`:

| `unknown_cost` | What happens |
|---|---|
| `allow` | It starts. This is the default |
| `approve` | It waits, paused, until you choose `approve_cost`. The approval counts for that run. `allow_unknown_cost` in the request for a run gives it in advance |
| `refuse` | It does not start |

Models on your own computer (Ollama) send no bill and are not asked about.

A limit in seconds also ends an attempt that is running. The worker ends its tool, and the server ends the attempt even if the worker does not. A limit in requests counts the calls to native models and to A2A services. The A2A client stops when it is reached. Other tools do not say how many requests they make.

### This is not a ceiling for an invoice

These budgets decide whether CostraMesh starts more work. They cannot hold back a provider. A tool reports when it is done, a forecast can be too low, and work outside CostraMesh is not counted. **Set a spending limit at the provider** if you need a real ceiling.

The older **Workspace token ceiling** still applies to native agents only.

## Reports arrive once

The local worker sends the usage as soon as the tool ends, also when the run was cancelled or lost. If the server cannot be reached, it keeps the report in `usage/` in its folder and sends it at the next start. The lease identifies the attempt, so a repeated report changes nothing. A tool that was stopped by force gives no total. For Claude Code the worker then uses the tokens of the messages it saw.

| Request | Purpose |
|---|---|
| `GET /usage/spending` | Totals of each kind, agents, limits and provider figures |
| `GET /usage/attempts` | Every attempt with its reservation. `state` and `limit` narrow the list |
| `PUT /usage/limits` | Set `scope`, `subject`, any of `tokens`, `amount_usd`, `seconds`, `attempts` and `requests`, and `warn_percent`. Without any number the limit is removed |
| `PUT /usage/policy` | The rule for unknown cost. Without `agent` it is the one of the sandbox. `null` removes it |
| `POST /usage/statements` | Add a provider figure once for each `key`: `basis` (`confirmed`, `invoiced`), `provider`, `starts`, `ends`, `amount_usd` |
| `POST /gateway/worker/runs/{id}/usage` | A worker reports an attempt, also after its lease ended |

Only coordinators see spending.
