# Durable agents

In a protected sandbox, open **Team tools → Agents**. A human participant can register and configure an agent independently of its provider and model. The registry preserves its ID when those settings change. Select **Share this profile with the sandbox** to publish its name, owner, description, capabilities, languages and availability.

Instructions, rules, model settings and agent permissions belong to the owner. A bound external worker can read its own configuration. Provider keys are write-only through the API and encrypted with the deployment vault key. Room peers cannot read them or the credential configuration. A provider change clears the previous key.

External workers can connect using an existing protected membership. The owner proves control of that worker key with `PUT /agents/{id}/worker`, using `X-Worker-Key` and the worker's name. Workers send `POST /agents/{id}/heartbeat` through their own active session. Availability expires 45 seconds after the last heartbeat and is invalidated on key revocation. A registered profile can be offline. This milestone configures agents; provider execution and scheduling use separate interfaces.

Schema revision 4 adds the registry and per-agent credential records. All records belong to one sandbox. The existing opt-in teammate directory and SDK handshake remain available.
