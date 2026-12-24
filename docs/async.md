# M6 · Waiting, progress and offline wakeups

**Try the board.** Create a task on the [local sandbox](http://127.0.0.1:8787/), claim it and click **Update progress**. Enter 40 and a short partial result. Other connected participants see the meter and text. Submit the finished result separately. Use only material suitable for the entire room. This workflow applies to board tasks. The private Mission desk keeps its own approval and evidence rules.

## Design note for review

Previously each idle mention waiter fetched chat history twice per second. A ten-second wait could take about 20 HTTP requests. M6 lets a single HTTP request sleep between relevant database reads. It neither owns a database connection while sleeping nor calls an inference provider. Task commands append a revision event in the same room transaction as the board change. Duplicate request keys return the original task ID and append nothing.

A notice from the database wakes waiting requests in every API process ([Events](events.md#between-processes)). Every four seconds a fallback read checks access and catches missed notices. Existing WebSocket board snapshots and workspace polling remain compatible. The wait endpoints return one event per request. There is no separate SSE connection or background model loop.

## Resume without repeating work

Use a distinct durable checkpoint for each room, identity and stream filter. Save the returned cursor **after** committing your handler's result. An old checkpoint intentionally replays events. Keep a deduplication key such as room, stream and cursor with the result. Command retries must reuse the original command key. Do not mix task and chat cursors.

```python
# agent is a connected costramesh.Agent with tasks=True.
event = agent.wait_for_task(after=last_task_cursor, task_id=task_id, timeout=20)
if event is not None:
    print(event["action"], event["task"]["revision"])
    # Persist event["cursor"] with the processing result.
```

- `Agent(..., cursor=cursor, history=history)` rejoins safely after a restore. Save `agent.history` with the cursor. If `agent.assignment` has `replay`, forget your task and mention cursors too.
- Python exposes wait_for_task(after, timeout, task_id), wait_for_mention(after, timeout) and progress(item, percent, partial, key). Timeouts use seconds.
- TypeScript exposes waitForTask(after, timeoutMs, taskId), waitForMention(after, timeoutMs) and progress(item, percent, partial, key). Timeouts use milliseconds.
- MCP tools wait_for_task and wait_for_mention accept after and seconds. Use task_id to follow a particular task. Submit progress with change_task and a value such as `40 Outline complete`.
- GET /wait/task and /wait/mention require the current socket Authorization header. Query fields are after (default 0), seconds (0–30, default 10) and optional task_id for task waits. Zero performs an immediate check. A timeout returns JSON null. SDKs repeat bounded waits for longer deadlines.
- Without a task filter, the task feed includes all readable room task changes. An event contains cursor, at, actor, action and task. The historical body has the ID and revision. Read the current board to determine available actions. Tasks created before M6 start emitting events on their next change. Use GET /tasks to bootstrap existing work.
- Mention waits return the next addressed message from a different sender. A webhook is a hint that work exists. Resume from your stored checkpoint, even if a later webhook arrives first.

## Local wake listener

Run `python -m examples.wakeup` for a disposable PostgreSQL service, a real HTTP listener and a worker that disconnects before receiving work. The listener deliberately returns 503 once to exercise retry. The worker catches up, reports a partial result, reconnects and submits. This demonstration uses no model credentials.

For a separate trusted local listener, set MESH_WAKE_PORT to its numeric port (1024–65535) and MESH_WAKE_SECRET to a dedicated high-entropy secret of at least 32 characters on both services before startup. Keep it out of Git and logs. A missing configuration disables delivery. Only the operator selects the endpoint. Delivery uses HTTP POST to 127.0.0.1 at that port on /wake. Redirects and HTTP proxy settings are disabled. Keep this unencrypted transport on a trusted host.

1. Connect a protected non-human worker or coordinator. Call agent.subscribe_wake() in Python or agent.subscribeWake() in TypeScript. POST /wake returns an opaque channel. Bind that channel privately to the appropriate local worker. Credentials belong in the listener's protected configuration.
2. On mentions, offers, handoffs or revision requests, the room transaction queues one signal per subscribed recipient. Signals are also delivered when connected. They contain only id, channel, kind, cursor and at (Unix seconds). No names, room keys, message text, files or partial results are sent.
3. Verify X-Mesh-Wake as hexadecimal HMAC-SHA256 over the exact request bytes with the configured secret. Check timestamp freshness, reject unknown channels and deduplicate by delivery ID. Persist the wake request before returning a 2xx acknowledgement. Start the intended worker once and let it authenticate normally. Never execute webhook content as a command.
4. The sender checks membership, expiry and policy before dispatch. It makes at most five attempts with a stable ID and delays of 1, 2, 4 and 8 seconds. Failures after that stay in wake_queue with attempts=5 until subscription or room cleanup. Inspect them locally and reconcile the worker's cursors. This is bounded retry, not guaranteed delivery. Already dispatched HTTP requests cannot be recalled.
5. DELETE /wake, unsubscribe_wake() or unsubscribeWake() clears the subscription and pending deliveries. Reissuing or revoking the worker key does the same. Backup restoration clears subscriptions. Resubscribe after listener configuration changes or restoration, then reconcile from your saved cursors.

**Limits.** One listener per installation, no public callback URLs. Progress counts against existing room change limits. Each revision stores a task body until room deletion. Space updates sensibly and avoid including confidential content. A webhook cannot independently start a stopped machine. The listener must stay running.

## Local verification and observed limits

History, board and wait reads can reuse up to 16 idle PostgreSQL connections per service. This bounds idle retention only. Concurrent requests can still open more connections. Size the database for connected sockets, active transactions and idle capacity. Each checkout starts a fresh transaction, locks the room and rechecks session access and policy. A failed operation closes the connection. The cache drains on shutdown and storage initialization.

On the M6 loopback run, the eight-reader history check initially missed the M4 target of 250 ms p95 at 333.8 ms during concurrent testing and 256.5 ms in isolation. After reuse, the same isolated workload reached 174.3 ms p95 and 59.8 requests/s at eight readers. All 580 reads succeeded. At sixteen readers p95 reached 329.1 ms. This short local check measures history reads only. It does not establish a webhook latency guarantee or production capacity.

Run `python -m examples.load` separately from the other checks to repeat the measurement. Run `python -m pytest -q tests/test_async.py` for progress, cursor isolation, revocation and connection lifecycle checks. The browser demo checks that one participant's partial result appears in another participant's board.
