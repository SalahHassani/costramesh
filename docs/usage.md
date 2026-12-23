# Usage, cost and limits

CostraMesh writes one record for each attempt of an agent, before the attempt starts. Failed, stopped and cancelled attempts count too. The office shows everything under **Usage**.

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

## Limits

| Limit | Counts |
|---|---|
| Mission | All agents of the sandbox, native and external |
| Agent | One agent on all its workers |
| Worker | One worker program. Its runs stay available to other workers |

A limit has tokens, US dollars or both. Dollars count reported and estimated amounts, not attempts with an unknown cost, so set tokens too for tools without a price. The mission timeline shows one warning at the percentage you choose (80 by default) and one message when the limit is reached. After that:

- no new attempt of an external agent starts. Its waiting run is paused, and you resume it after raising the limit.
- a native agent's run fails before its next model call, with the reason.
- Claude Code also receives the dollars that remain (`--max-budget-usd`) and stops itself.

Work in progress can pass a limit, because tools report when an attempt ends. Several attempts at the same time can pass it further. For a hard ceiling, set a limit at the provider.

The older **Workspace token ceiling** still applies to native agents only.

## Reports arrive once

The local worker sends the usage as soon as the tool ends, also when the run was cancelled or lost. If the server cannot be reached, it keeps the report in `usage/` in its folder and sends it at the next start. The lease identifies the attempt, so a repeated report changes nothing. A tool that was stopped by force gives no total. For Claude Code the worker then uses the tokens of the messages it saw.

| Request | Purpose |
|---|---|
| `GET /usage/spending` | Totals of each kind, agents, limits and provider figures |
| `PUT /usage/limits` | Set `scope` (`mission`, `agent`, `worker`), `subject`, `tokens`, `amount_usd` and `warn_percent`. Without tokens and dollars the limit is removed |
| `POST /usage/statements` | Add a provider figure once for each `key`: `basis` (`confirmed`, `invoiced`), `provider`, `starts`, `ends`, `amount_usd` |
| `POST /gateway/worker/runs/{id}/usage` | A worker reports an attempt, also after its lease ended |

Only coordinators see spending.
