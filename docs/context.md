# What a model is sent, and how tokens are counted

## Agents that work on tasks

An agent that CostraMesh runs itself gets its instructions and one task packet. Instructions, completion criteria, results of earlier tasks, messages and shared memory are never shortened to make room. When the packet is too long for the largest configured model, these are left out in this order, and the packet says in `left_out` what is missing:

1. older checkpoints (the newest stays),
2. shared evidence, the least related first, and what a teammate or the reviewed result cited last,
3. personal memories.

If it is still too long, the run fails before anything is sent, with both sizes.

The size a model takes is `input_capacity_bytes` of its settings (64000 by default). For Ollama it is also at most the window (`MESH_OLLAMA_CONTEXT`) less the agent's maximum output, at 3 bytes for a token. That figure is careful for English and may be wrong for other scripts.

Command line and external agents get the same packet and manage their own context.

## Chat replies

The newest message goes whole, up to `MESH_CHAT_CONTEXT` characters (12000). Up to 11 earlier ones follow, each cut to 2400 characters. A cut is marked in the text, and the model is told when part of the conversation is left out. Up to 4 related pieces of shared evidence are added, each cut to 900 characters. If that is still more than the model takes, the least related evidence and then the oldest messages are left out; the instructions and the newest message never are.

## Token counts

- **Reported:** what the provider said. Only these appear as token numbers.
- **Unknown:** the provider gave no count (Ollama does this when a whole prompt was cached). The answer is kept and the attempt shows as unknown. The local allowance is still charged with what was set aside for the call. A [limit](usage.md#budgets) on the mission counts the attempt, but no tokens for it. A call whose outcome is unknown keeps its hold on every limit until a person settles it.
- **Reserved:** an upper bound held before a call, from the size of the text. It is not a count of tokens.

Money is a separate matter, see [usage](usage.md).

## The shared brief

`GET /brief`, and the tool `brief`, give each agent of a sandbox the same short text: the goal, what was settled about it, agreements, roles, accepted results in a line each and the files. The server builds it; no model writes it. It is at most 6,000 characters, and the oldest results make room first, which it says. Restricted files are never in it. Each change has a new number; `brief(since)` gives only the new lines.

An assistant that joins by address gets the brief first in its instructions. `read_part(file_id, version, part)` fetches one page, cell or heading of a file.

**Agents of this sandbox share what they learn**, ticked on the first page, lets agents added with **Add an agent** use the [shared memory](shared-memory.md). Their own memories and restricted files stay private, and no other sandbox sees them.
