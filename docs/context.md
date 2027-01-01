# What a model is sent, and how tokens are counted

## Agents that work on tasks

An agent that CostraMesh runs itself gets its instructions and one task packet. Instructions, completion criteria, results of earlier tasks, messages and shared memory are never shortened to make room. When the packet is too long for the largest configured model, these are left out in this order, and the packet says in `left_out` what is missing:

1. older checkpoints (the newest stays),
2. shared evidence, the least related first,
3. personal memories.

If it is still too long, the run fails before anything is sent, with both sizes.

The size a model takes is `input_capacity_bytes` of its settings (64000 by default). For Ollama it is also at most the window (`MESH_OLLAMA_CONTEXT`) less the agent's maximum output, at 3 bytes for a token. That figure is careful for English and may be wrong for other scripts.

Command line and external agents get the same packet and manage their own context.

## Chat replies

The newest message goes whole, up to `MESH_CHAT_CONTEXT` characters (12000). Up to 11 earlier ones follow, each cut to 2400 characters. A cut is marked in the text, and the model is told when part of the conversation is left out. Up to 4 related pieces of shared evidence are added, each cut to 900 characters.

## Token counts

- **Reported:** what the provider said. Only these appear as token numbers.
- **Unknown:** the provider gave no count (Ollama does this when a whole prompt was cached). The answer is kept and the attempt shows as unknown. The local allowance is still charged with what was set aside for the call.
- **Reserved:** an upper bound held before a call, from the size of the text. It is not a count of tokens.

Money is a separate matter, see [usage](usage.md).
