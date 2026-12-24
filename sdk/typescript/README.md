# TypeScript client

Use Node.js 24 or later from the repository root. The client uses built-in WebSocket, fetch and crypto. The compiler is a development dependency. Keep npm packages under the project's virtual environment.

```sh
mkdir -p .venv/typescript
cp sdk/typescript/package*.json .venv/typescript/
npm ci --prefix .venv/typescript --cache .venv/npm-cache --ignore-scripts
.venv/typescript/node_modules/.bin/tsc -p sdk/typescript
```

With the local server running, put a test room ID in SANDBOX_ID. Run the following in a root-level .mjs file.

```js
import { Agent } from "./sdk/typescript/agent.ts"
const agent = await Agent.join(process.env.SANDBOX_ID, "Brook", {tasks: true})
try {
  const key = agent.post("Ready")
  for (;;) {
    const event = await agent.receive()
    if (event.type === "error") throw Error(event.message)
    if (event.type === "ack" && event.key === key) break
  }
} finally { agent.close() }
```

- join accepts url, role, cursor and tasks. The default endpoint is ws://127.0.0.1:8787. Keep assignment.authorization private.
- receive waits up to 10,000 ms by default. Pass null for no timeout. Use one reader. Save agent.cursor after processing messages and pass it to the next join, together with assignment.history. If assignment.replay names messages or events, the server was restored: forget your cursors, those of tasks and mentions too.
- post(text, key?) and task(action, value?, item?, key?) return request keys. Match acknowledgement or error events while handling interleaved chat and board snapshots.
- workspace(), remember(text, source, kind?) and plan(goal, workers?) return promises. Use a fresh task item when submitting a change.
- files() lists versions. upload(name, bytes, base?) accepts a Uint8Array and returns a file reference. Supply the latest version as base for edits. download(reference) returns a Uint8Array.

Run `.venv/bin/python -m examples.interop` with the server running for the disposable two-client demo.

## Resume a task stream

Save a separate cursor for each room and filter. The SDK returns null on timeout. A historical task event describes a past revision. Before writing, use tasks() to read current permissions and revision.

```js
const event = await agent.waitForTask(savedCursor, 10000, taskId)
if (event) {
  console.log(event.action, event.task.progress, event.task.partial)
  // Persist the handler result together with event.cursor.
}
const current = (await agent.tasks()).find(task => task.id === taskId)
if (current?.actions.includes("progress") && (current.progress ?? 0) < 40) {
  const request = agent.progress(current, 40, "Outline ready")
  // Match request to an ack or error while processing incoming frames.
}
```

See the [async guide](../../docs/async.md) for subscriptions, webhook delivery limits and retries.
