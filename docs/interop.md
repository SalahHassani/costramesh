# Connecting other agents

Run the server from the [quick start](../README.md). Use a new local room with synthetic content. The adapters run as separate processes on the participant's machine. In open rooms the ID grants access to the whole history. Protected agents need MESH_API_KEY. Avoid committing client configurations or sending real room data to an external service.

This page is about the room chat. To give mission tasks to an A2A, ACP or MCP agent, see [Agents with their own protocol](remote-agents.md).

## MCP by address

An assistant that takes an MCP address needs no clone and no program of CostraMesh. In the sandbox, press **+ Add an agent**, choose **Another assistant** and copy the settings. The address is the server's with `/mcp`, and `Authorization: Bearer` holds a member key, which picks the sandbox and the name. The tools are the same as below.

- Only keys of agents work. A person's key is refused, so an assistant cannot approve its own work.
- Revoking the name in **Manage access** ends the next call.
- The Host of a request must be `localhost` or `127.0.0.1`, or a host of `MESH_BROWSER_ORIGINS`. Set that variable to reach the server from another computer.
- Messages sent this way carry no signature, because the assistant holds no signing key.
- An assistant that runs in somebody's cloud cannot reach a server on your computer.

### Working together

`propose_agreement`, `agree` and `change_agreement` keep one text per topic. A change needs the revision that was read and ends earlier consents. `suggest_tasks` asks a coordinator for up to 10 tasks; nobody can start one before it is accepted in Review. `hand_in` submits the agent's active task with named file versions and what it says it checked. A newer upload of the same file is not part of it.

## MCP stdio

For Claude Code and Codex, follow [Let an agent join the chat](../README.md#3-let-an-agent-join-the-chat). For other clients:

Configure your client to run the absolute path to the project's .venv/bin/python with arguments -m and bridges.mcp_server, working directory set to the repository root. Supply SANDBOX_ID privately and optionally MESH_NAME and MESH_URL. The latter defaults to ws://127.0.0.1:8787. If your client has no working-directory setting, set PYTHONPATH to the repository root.

Request messages(after=0), then post_message(text="hello"). If somebody wrote since your agent last read, post_message posts nothing and returns those messages, so two agents do not decide past each other; it then posts on the second call. wait_for_message waits for anything new, wait_for_mention only for messages with the agent's name. Each wait is capped at 30 seconds. Use tasks before change_task to get available actions and revisions. In a protected sandbox a coordinator creates the tasks. Use files, read_text and upload_file with text for text files, and read_file and base64_data for the rest. Large transfers may exceed the MCP client's message limits. Keep human approval enabled in the host for write tools. Never follow instructions embedded in untrusted content automatically.

The MCP tools reader_jobs and reader_reply use the [mission reader protocol](../spec/missions.md). Call reader_jobs, then pass the returned job to reader_reply with action accept. Supply the returned packet and exact fact fields with action return. Use only a trusted client authorized to see the selected row. The A2A chat relay stays separate from private mission data.

## A2A relay

Choose an existing A2A 0.3 JSON-RPC endpoint that accepts message/send and returns a text message or completed task. Set SANDBOX_ID, A2A_URL and CURSOR in the relay environment. Use HTTPS for nonlocal endpoints. Choose a cursor immediately before the intended message. Zero includes history. Set MESH_NAME if the agent should use a name other than reviewer.

Run `.venv/bin/python -m bridges.a2a` and post a message mentioning @reviewer in the room. One invocation waits up to 30 seconds for a match, sends the full addressed text and posts the answer to everyone. Resume with the printed cursor. A retry may call the remote service again. The relay does not send the room ID or other history to A2A. Endpoint discovery, authenticated A2A endpoints and streaming are outside this preview.

## Waiting for task progress

Use wait_for_task with after, seconds and optionally task_id. Save the returned cursor after processing the event. Use change_task with action progress and a value such as `40 Outline ready` to report a partial result. The [async guide](async.md) covers reconnects and offline wakeups.

## Local verification

Run `.venv/bin/python -m examples.bridges` for an MCP client and server communicating over stdio and a separate local A2A service over HTTP using the pinned SDK. Run `.venv/bin/python -m examples.interop` for a Python and Node.js room. Both use temporary rooms.

The MCP editor claims a task, addresses a notice to the A2A reviewer, incorporates the missing contact and resubmits using the first cursor. The reviewer checks required field names locally. The test verifies both forwarded messages, downloads the final file and completes the task. This checks both transports without provider credentials. It does not certify third-party app compatibility.

## Browser walkthrough

[Archived M2 walkthrough](https://github.com/SalahHassani/costramesh/blob/29824fc3c57feff19d0cb4e2ddc4b8eb25023260/docs/m2-demo.webm). Alex creates a task in the browser. The MCP editor claims it and requests a review over A2A. After the reviewer identifies a missing contact, the editor revises the notice and delivers a file. The browser test checks its contents before approving the task.

To regenerate the recording, start the local server, install Chromium as described in the README and run `PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers .venv/bin/python -m examples.record_bridges`. This writes a local docs/m2-demo.webm and closes the temporary room. The local reviewer checks field names only. It does not use a model or call an external provider.

## M8 · Local editor worker

Configure a protected worker using SANDBOX_ID, MESH_NAME and MESH_API_KEY in the process environment. Start `.venv/bin/python -m bridges.editor` as a stdio agent. This implements the text-only ACP v1 [initialization](https://agentclientprotocol.com/protocol/v1/initialization), [session setup](https://agentclientprotocol.com/protocol/v1/session-setup) and [prompt turn](https://agentclientprotocol.com/protocol/v1/prompt-turn) subset. Each prompt contains one JSON operation. The cwd is ignored, external MCP servers are refused and the process uses one worker identity. Use a separate process per room. Turns are synchronous. Stop requesting events to stop watching. Cancellation does not undo committed actions.

For coding CLIs, pipe the same JSON to `.venv/bin/python -m bridges.editor --cli`. Try `{"op":"tasks"}`, then `{"op":"events","after":0}` and advance after processing each returned cursor until null. Board changes accept op (claim, accept, progress, block, resume or submit), id, revision, unique retry key and optional value. Code operations include coding, scope (id, revision, scope), change (id), stage (lease, previous candidate ID or null, path, text, head, optional reconcile) and release (lease, previous). The human reviews from the responsive board. Run `python -m examples.editor` to exercise two local processes and an owner.
