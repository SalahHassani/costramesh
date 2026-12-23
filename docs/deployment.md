# Worker deployment and trusted remote access

CostraMesh runs locally with one FastAPI process and embedded PostgreSQL. That process normally starts two worker lanes. Browser sessions are process-local. Model, artifact and mission work persists in PostgreSQL and can run through separate worker processes.

## Separate API and worker

Give the API and worker processes the same dedicated `DATABASE_URL`. Configure `MESH_VAULT_KEY` through the operator's secret store if agents use provider credentials. Keep the key and database configuration out of command history and Git.

In the API service environment set `MESH_EMBEDDED_WORKER=0`, then start it from the checkout.

```sh
python -m uvicorn server:app --host 127.0.0.1 --port 8787 --ws-max-size 65536
```

In each worker service environment use the same database and vault key.

```sh
python -m worker_service --concurrency 2 --startup-timeout 60
```

The API applies the schema migrations. Workers wait for the matching revision and never apply migrations. One to eight lanes are available per process. Workers claim jobs through PostgreSQL leases. The API can stop while an independent worker drains already authorized work. A worker heartbeat expires after 20 seconds, and normal shutdown releases the heartbeat after current work drains. Interrupted hosted model calls remain indeterminate until an operator reconciles usage.

`GET /ready` checks the API's schema and storage. `GET /worker-ready` checks for a recent worker heartbeat. An authenticated `GET /runtime/health` includes the shared lane count and queued or indeterminate jobs in that caller's sandbox. A heartbeat measures worker liveness. Use job receipts to check results or timeouts.

For the local Compose demo, the default command keeps the embedded worker. To exercise the separate worker profile use the following command.

```sh
MESH_EMBEDDED_WORKER=0 docker compose --profile split-worker up --build
```

The Compose password is a local demo value. It does not publish PostgreSQL. The worker profile uses the same vault key setting as the API service.

## Trusted remote access

Keep PostgreSQL and the application listener private. For a trusted second machine, forward the server's loopback port and open the forwarded address locally.

```sh
ssh -N -L 8787:127.0.0.1:8787 operator@trusted-host
```

For HTTPS deployment, put a reverse proxy in front of the loopback API, preserve the public Host header, and forward WebSocket upgrades. Set `MESH_BROWSER_ORIGINS` to an exact comma-separated list such as `https://workspace.example`. Allow forwarded headers only from the actual proxy address in Uvicorn. Configure the proxy's request body and connection limits for your deployment. [Uvicorn settings](https://uvicorn.dev/settings/)

With no origin list configured, browser WebSocket requests must match the request scheme, host and port. Native clients can omit the Origin header and still use the protected room handshake. Browser origin checks supplement the existing credential, room and policy checks. A process accepts up to 256 concurrent sockets and up to 48 per peer. The documented launch also bounds WebSocket messages to 64 KiB. [OWASP WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html)

## Restore and rollout

Stop writers and workers before upgrading or restoring. Keep the database dump and vault key separate. New archives inventory the durable planner, knowledge-review, agent-runtime and artifact-check tables alongside earlier data. Restore clears heartbeat records and stops jobs that may have already been dispatched by the source installation. Compare current revocations with the source installation before reconnecting clients. Start the API first and then verify the workers. [Release and recovery instructions](release.md)

Independent worker execution was exercised against a local PostgreSQL instance. Running across physical hosts, validating a public TLS deployment and reviewing a hostile repository execution environment remain release gates. The artifact checker supports fixed verification commands only.

## Optional integrations

Set these in the API and worker environments. Rooms and agents cannot change them.

| Variable | Purpose |
|---|---|
| `MESH_WEB_HOSTS` | Comma-separated exact HTTPS hosts that `web.fetch` may read |
| `MESH_MCP_SERVERS` | JSON such as `{"docs":{"url":"https://mcp.example.org/mcp","token_env":"DOCS_MCP_TOKEN"}}` |
| `MESH_CHECK_CONTAINER` | `docker` or `podman`, on a dedicated worker host |
| `MESH_PYTHON_RUN_IMAGE`, `MESH_NODE_RUN_IMAGE`, `MESH_TYPESCRIPT_RUN_IMAGE`, `MESH_JAVA_RUN_IMAGE`, `MESH_CPP_RUN_IMAGE` | Pinned image digests for workspace checks |
| `MESH_MODEL_PRICES` | Prices for cost estimates. See [usage](usage.md) |
| `MESH_KEEP_HISTORY_DAYS`, `MESH_ARCHIVE_DIR` | Archive the history of accepted missions. See [data lifecycle](retention.md) |

A worker that starts containers controls its host's container service. Give it a separate host without other secrets, and never mount the container socket into the application containers.

## External agents

The gateway for Claude Code and Codex is part of the API and needs no extra service or variable. Workers only make outgoing requests to `/gateway/worker`, so the machine they run on opens no port. Over a network, give them an HTTPS address. The worker accepts plain HTTP only for the local computer. A proxy must allow request bodies of 5 MiB and responses of 20 MiB for files and code.

Upgrading adds schema revisions 21 and 22, which only add tables and columns, 23, which changes when seven references are checked so that a sandbox with mission tasks can be removed, 24, which adds one table and one index for [data lifecycle](retention.md), 25, which adds three tables for [usage](usage.md) and copies earlier usage into them, and 26, which adds one column that names the attempt a returned file came from. After a restore every worker key is revoked. [External agents](external-agents.md)

## TLS example (not yet exercised)

Run a reverse proxy on the same host and keep port 8787 on loopback. This Caddy configuration obtains a certificate and forwards WebSockets.

```
mesh.example.org {
    reverse_proxy 127.0.0.1:8787
}
```

Set `MESH_BROWSER_ORIGINS=https://mesh.example.org`.

## Durable and process-local state

Missions, tasks, runs, messages, tool receipts, workspaces, checks and heartbeats are in PostgreSQL. Session tokens, WebSocket connections and connection limits belong to one API process and end with it. Run one API process. Several workers can share the database.

Federation still covers only the existing peer links. Messages, tools, workspaces, knowledge and credentials are never sent to a peer.

## Open production gates

Not done: a real remote deployment with TLS, a second-host restore, an independent security review, several API processes, sustained load tests, and an owner recovery procedure. Do not call this version production-ready.
