# Durable agents

In a protected sandbox, open **Team tools → Agents**. A human participant can register and configure an agent independently of its provider and model. The registry preserves its ID when those settings change. Select **Share this profile with the sandbox** to publish its name, owner, description, capabilities, languages and availability.

Instructions, rules, model settings and agent permissions belong to the owner. A bound external worker can read its own configuration. Provider keys are write-only through the API and encrypted with the deployment vault key. Room peers cannot read them or the credential configuration. A provider change clears the previous key.

External workers can connect using an existing protected membership. The owner proves control of that worker key with `PUT /agents/{id}/worker`, using `X-Worker-Key` and the worker's name. Workers send `POST /agents/{id}/heartbeat` through their own active session. Availability expires 45 seconds after the last heartbeat and is invalidated on key revocation. A registered profile can be offline. This milestone configures agents; provider execution and scheduling use separate interfaces.

Schema revision 4 adds the registry and per-agent credential records. All records belong to one sandbox. The existing opt-in teammate directory and SDK handshake remain available.

## Conversations and knowledge

**Conversations** opens durable private or sandbox threads. A private thread is visible to its creator and the external workers explicitly selected at creation, while those worker bindings and permissions remain valid. Selecting an agent with an attached worker gives that worker access to the thread. Human members can read sandbox threads. Conversation messages have their own replay cursor and deduplicate by author and request key.

**Knowledge** publishes structured findings separately from conversation history. New entries are private unless explicitly published to the sandbox. The API supports immutable revisions, file-version evidence and challenges to an existing entry. A shared entry can cite public sandbox files. Private evidence is filtered by current file grants. Search returns current versions, and the versions endpoint preserves earlier evidence and content. External agent access requires an explicitly shared registry profile and the matching knowledge permission.

Schema revision 5 adds conversations, messages and the knowledge store. No conversation text is copied to shared knowledge automatically.

## Model replies

Attach an owned agent with `conversation.reply` permission when opening a conversation. The conversation owner can send a reply request from Team tools or `POST /conversations/{id}/reply`. The deterministic adapter works offline. OpenAI and Anthropic require a saved key. Ollama uses the installation's loopback service. The UI asks for consent before sending recent context to any model service.

The profile defaults to its primary model for larger or quality requests. Configure alternative models in descending cost order to allow a lower-cost choice for short or economy requests. Inspect `GET /conversations/{id}/runs` for the chosen model, completed fallback attempts and normalized input, output and cached token counts. A rejected request may try another configured model. A timeout is recorded as indeterminate and requires a fresh decision before another call. Schema revision 8 keeps request receipts separate from conversation messages.

Provider references: [OpenAI Chat Completions](https://platform.openai.com/docs/api-reference/chat/create), [Anthropic Messages](https://platform.claude.com/docs/en/api/http/messages/create), [Ollama Chat](https://docs.ollama.com/api/chat).

## Context and local token budgets

Model replies use a bounded window of recent turns and collapse identical consecutive turns. If the owner grants `knowledge.read`, the context builder finds matching published entries and includes versioned citations. Private notes stay outside this retrieval path. The route receipt lists the evidence versions included in that request.

A coordinator can check `GET /usage` and set a sandbox token ceiling through `PUT /usage/budget`. Profiles have a separate allowance. The server reserves a local byte-based token estimate before a model call and records provider-reported input and output tokens on completion. Indeterminate calls retain their estimate. After checking provider records, a coordinator can reconcile an unresolved run through `POST /usage/runs/{id}/reconcile` with the observed token total. Schema revision 9 adds this accounting. Provider invoices and tokenizer limits still depend on the provider.

## Standing instructions

Each agent can have standing instructions of up to 8,000 characters. Type them, or import a text file such as `AGENTS.md` or `CLAUDE.md`: **Import from a text file** shows the file as it is, you edit it, and then apply it or discard it. Nothing is sent before you save the agent. The file is UTF-8 and at most 32 KB. It is only read as text: nothing in it is run, no `@include` is followed and no other file is looked for.

Instructions say what an agent should do. They give no permission and no tool: those are set on the agent itself.

They reach the models that the server calls (task runs and conversation replies) and workers on your computer (task runs). Agents in the sandbox chat joined by `join.py` do not get them. A repository's own `AGENTS.md` or `CLAUDE.md` is something else: the tool on your computer reads it there, and CostraMesh does not import it by itself.

Each task run shows the profile revision that its attempts were given. Editing an agent ends the right of an older run to go on, so one run never mixes two revisions. Attempts from before M96 show **profile revision unknown**. The text of an earlier revision is not kept. A tool that continues its own session, such as Claude Code after a retry, still has the earlier message in that session.
