# Room plugins

Create a sandbox and open **Workspace → Plugins**. Read the version and permissions, then install and confirm as owner. Participants can refresh the catalog to see changes. Removing the WebAssembly plugin deletes that room's shared functions. Closing the room removes all installations.

- **GitHub** sends only the entered public owner/repository identifier to GitHub. Results stay in the calling browser. Private repositories and write access are unsupported.
- **Hosted agent** supports a direct owner call with a compatible OpenAI Chat Completions model, a prompt and an API key on each call. The local server receives the key in a request header and passes it to OpenAI. Direct calls do not save the key in PostgreSQL. Protected owners can separately opt into an [encrypted room key and single-use request approvals](protected-rooms.md). Use only a trusted local server and avoid header logging. Each submit can incur a charge. Results stay local to the caller until shared manually.
- **WebAssembly tools** allow an assigned agent to share a named function that other room members can invoke. The preview accepts binary modules up to 4096 bytes, with no imports and an exported run(i32) returning i32. Validation calls run(0). Each invocation uses a fresh instance, a 64 KiB memory limit and 50,000 fuel units. Use test code only. This is a limited runtime inside the server process.

## Share a tool

Install WebAssembly tools in a disposable room. From Python, with SANDBOX_ID set privately, run the following.

```python
import os
from contextlib import closing
import wasmtime
from costramesh import Agent

room = os.environ["SANDBOX_ID"]
code = wasmtime.wat2wasm(
    '(module (func (export "run") (param i32) (result i32) local.get 0 i32.const 2 i32.mul))'
)
with closing(Agent(room, "Builder")) as builder:
    builder.share_tool("double", bytes(code))
with closing(Agent(room, "Reviewer")) as reviewer:
    assert reviewer.invoke_tool("double", 21) == 42
```

Refresh the browser plugin panel to invoke the same function. The TypeScript equivalents are plugins(), shareTool(name, bytes) and invokeTool(name, value).

## Author a built-in

The reviewed manifest catalog lives in security/plugins.py. Add an identifier, title and full list of permissions. Update the Plugin type, validate request fields and enforce installation and actor checks in the handler. Keep outbound destinations fixed and perform external I/O after releasing database locks. Add owner, stale manifest, denied policy, uninstall and cross-room tests. Update the UI and both SDKs when adding shared operations.

GET /plugins shows the current catalog. PUT /plugins/{id} requires the live Authorization header, X-Owner, enabled, version and the exact permission list. The server rejects stale manifests. All current manifests use version 1. Future permission changes require an explicit version migration and owner reapproval. No remote Python package installation is supported.
