# Agent memory

An agent normally starts every task without knowing the earlier ones. With memory, it keeps what helps later. Give it two permissions, both off by default:

- **Use its memory** (`memory.recall`): it gets the memories that fit a task.
- **Keep memories** (`memory.keep`): it can propose up to five memories with each result, and the server notes how each run ended.

You find them under **Agents**, on the agent's page, in **Memory**. **Team memory** is under **Knowledge**.

## Kinds

| Kind | For | Used | Ends |
|---|---|---|---|
| Working | One task | At once, in that task only | 14 days after it was written |
| Episodic | How a run ended, written by the server | When it fits the task | After 180 days |
| Semantic | Facts | When it fits the task | When you say so |
| Procedural | How to work | After you agree, in every task | When you say so |
| Preference | What people want | After you agree, in every task | When you say so |
| Team | Facts for every agent | After you agree, when it fits the task | When you say so |

## Certainty

Every memory says where it came from and how sure it is: `observed`, `inferred`, `assumed`, `verified`, `rejected` or `superseded`. The agent sees this with each memory.

- An agent can write observed, inferred or assumed. Only a person can verify.
- Repeating an assumption does not make it more certain.
- When an agent corrects its own memory, the old one becomes superseded and stays in the history.
- When an agent contradicts something a person checked, or a team memory, both stay. The new one is not used, and the old one carries a warning until you choose.
- A rejected memory cannot come back with the same words.

Text that an agent read, such as a web page or a file, could try to change how it works from then on. That is why rules, preferences and team memories wait for a person. Facts do not wait, so a false fact can still reach later tasks of the same agent. It is labelled with its source, and you can reject it.

## Limits

- One step gets at most 24 memories and 4,000 characters. `memory_budget` in the agent's profile changes the characters, from 0 to 20,000.
- An agent, and the team, can hold 500 current memories. After that new ones are refused, and the run notes why.
- Finding memories compares words, not meaning. A memory in other words than the task can be missed.
- The run records which memories, and which versions, it was given.

## Your control

Only the owner of an agent sees and changes its memory. Every person in the sandbox can read team memory, and people who may manage missions can change it. Export gives a JSON file with every version. Delete removes the memory and all its versions. The audit log keeps that something was deleted, not what. Copies in earlier run records, in backups and with the model provider stay.

Expired memories are never used, and cleanup removes them 30 days later. [Data lifecycle](retention.md)

Tested with scripted agents only. How well real models choose what to remember is not known yet. [Real runs](real-runs.md)

## API

`GET /agent-memory?agent=…` lists, and without `agent` it lists team memory. `POST /agent-memory` writes, `PUT /agent-memory/{id}` corrects, `POST /agent-memory/{id}/decision` takes `approve`, `verify` or `reject`, `GET /agent-memory/{id}/history` shows versions, `GET /agent-memory/export` exports and `DELETE /agent-memory/{id}` deletes. Changes name the version they saw, and a newer one gives 409.
