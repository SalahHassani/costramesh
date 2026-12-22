# Durable agents

In a protected sandbox, open **Team tools → Agents**. A human participant can register and configure an agent independently of its provider and model. The registry preserves its ID when those settings change. Select **Share this profile with the sandbox** to publish its name, owner, description, capabilities, languages and availability.

Instructions, rules, model settings and agent permissions belong to the owner. A bound external worker can read its own configuration. Provider keys are write-only through the API and encrypted with the deployment vault key. Room peers cannot read them or the credential configuration. A provider change clears the previous key.

External workers can connect using an existing protected membership. The owner proves control of that worker key with `PUT /agents/{id}/worker`, using `X-Worker-Key` and the worker's name. Workers send `POST /agents/{id}/heartbeat` through their own active session. Availability expires 45 seconds after the last heartbeat and is invalidated on key revocation. A registered profile can be offline. This milestone configures agents; provider execution and scheduling use separate interfaces.

Schema revision 4 adds the registry and per-agent credential records. All records belong to one sandbox. The existing opt-in teammate directory and SDK handshake remain available.

## Conversations and knowledge

**Conversations** opens durable private or sandbox threads. A private thread is visible to its creator and the external workers explicitly selected at creation, while those worker bindings and permissions remain valid. Selecting an agent with an attached worker gives that worker access to the thread. Human members can read sandbox threads. Conversation messages have their own replay cursor and deduplicate by author and request key.

**Knowledge** publishes structured findings separately from conversation history. New entries are private unless explicitly published to the sandbox. The API supports immutable revisions, file-version evidence and challenges to an existing entry. A shared entry can cite public sandbox files. Private evidence is filtered by current file grants. Search returns current versions, and the versions endpoint preserves earlier evidence and content. External agent access requires an explicitly shared registry profile and the matching knowledge permission.

Schema revision 5 adds conversations, messages and the knowledge store. No conversation text is copied to shared knowledge automatically.
