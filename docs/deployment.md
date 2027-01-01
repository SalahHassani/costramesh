# Deployment

This page describes the production setup, the parts it consists of and their settings. What to do in an incident is in the [runbooks](runbooks.md).

## Production setup

`deploy/production` runs CostraMesh on one Linux host with Docker Compose. It has been exercised with a local certificate authority and with a restore into a second, empty installation on the same computer. It has **not yet been run on a public address or on a second physical host**. [Real runs](real-runs.md)

```text
internet ── 80, 443 ── proxy (Caddy, TLS) ── app ── db (PostgreSQL, no way out)
                                             worker ─┤
                                             backup ─┤ dated, proven backups
                                             doctor ─┘ checks every minute, alerts
```

You need a host name that points to the host, and open ports 80 and 443. Nothing else is published. In `deploy/production`:

```sh
sudo ./secrets.sh                       # once. It never replaces anything
echo "MESH_DOMAIN=mesh.example.org" > .env
docker compose up -d --build --wait
docker compose exec doctor .venv/bin/python -m doctor --url https://mesh.example.org --backups /backups
```

`secrets/creation_code` has the code that a person enters to create a sandbox. If you upgrade an older installation, run `./secrets.sh` again to add it, and `secrets/audit_key` too.

The last command prints "No problems found." once the first backup is there. Then copy `secrets/vault_key` and `secrets/audit_key` to a safe place that is not where the backups go, and set up a copy of `backups` and `audit` to another computer. Until that copy exists, a lost disk loses everything.

| Setting in `.env` | Meaning | Default |
|---|---|---|
| `MESH_DOMAIN` | Public host name | required |
| `MESH_ALERT_URL` | Address that receives `{"text": "…"}` for a new or ended problem. It never contains names or content | none |
| `MESH_BACKUP_HOURS`, `MESH_BACKUP_KEEP` | Time between backups, and how many stay | 24, 14 |
| `MESH_BACKUP_RECIPIENT` | Seals backups for a key that is not on the server. See [sealed backups](runbooks.md#sealed-backups) | none, and the doctor mentions it |
| `MESH_API_COPIES` | Copies of the API. See [several API processes](#several-api-processes) | 1 |
| `MESH_METRICS_TOKEN` | Opens `/metrics` | none, and closed |
| `MESH_BACKUPS`, `MESH_SECRETS`, `MESH_AUDIT` | Folders on the host | `./backups`, `./secrets`, `./audit` |
| `MESH_AUDIT_KEEP_DAYS` | Days that [audit copies](audit-trail.md#copies) of a removed sandbox stay. `0` keeps them | 0 |
| `MESH_SUBNET`, `MESH_PROXY_ADDRESS` | Change both if `172.30.87.0/24` is taken | `172.30.87.0/24`, `172.30.87.2` |
| `MESH_CADDY_IMAGE`, `MESH_POSTGRES_IMAGE` | Pin these by digest for a fixed version | `caddy:2-alpine`, `postgres:16` |

What the setup does for you:

- **TLS.** Caddy obtains and renews the certificate, sends plain HTTP to HTTPS and sets `Strict-Transport-Security`. It replaces the forwarded addresses that a visitor sends, and the API believes only the proxy's fixed address. Without that, all visitors would share the limit of 48 connections for one address, or could choose their own.
- **Network.** The database is on a network without a way out, and only the proxy has open ports. Pages of other sites cannot connect.
- **Containers.** The programs run as an ordinary account without capabilities, on a read-only file system.
- **Secrets.** `DATABASE_URL`, `MESH_VAULT_KEY`, `MESH_AUDIT_KEY`, `MESH_PEER_SECRET`, `MESH_WAKE_SECRET`, `MESH_CREATION_CODE`, `MESH_METRICS_TOKEN` and the `token_env` of every MCP server can come from a file: set the same name with `_FILE` to its path. Setting both is an error. Each container gets only the secrets it needs. `backup` has no vault key, so an archive and its key are never in one place by accident.

`python -m doctor` checks the settings, the database, the worker, stuck jobs, whether the vault key opens every saved credential, the age of the newest backup, disk space, the certificate, and what the public address answers. It ends with 1 when there is a problem. The container on the host cannot report that the host is down. Run the same check from another computer, for example every five minutes with cron. It needs no secret there:

```sh
python -m doctor --url https://mesh.example.org
```

CostraMesh runs locally with one FastAPI process and embedded PostgreSQL. That process normally starts two worker lanes. Model, artifact and mission work persists in PostgreSQL and can run through separate worker processes.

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

With no origin list configured, browser WebSocket requests must match the request scheme, host and port. Native clients can omit the Origin header and still use the protected room handshake. Browser origin checks supplement the existing credential, room and policy checks. A process accepts up to 256 concurrent sockets, and all processes together up to 48 for one address. The documented launch also bounds WebSocket messages to 64 KiB. [OWASP WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html)

## Restore and rollout

Stop writers and workers before upgrading or restoring. Keep the database dump and vault key separate. New archives inventory the durable planner, knowledge-review, agent-runtime and artifact-check tables alongside earlier data. Restore clears heartbeat records and stops jobs that may have already been dispatched by the source installation. Restore also makes member keys invalid, and owners get a new one with their owner token. Start the API first and then verify the workers. [Release and recovery instructions](release.md)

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
| `MESH_WORKER_LANES` | Background jobs, so also native agent runs, that the built-in worker does at once: 1 to 8, 2 by default. [How many agents](team-sizing.md) |
| `MESH_MODEL_TIMEOUT` | Seconds a model provider may stay silent before the request is given up, 120 by default. A worker holds the step for twice this and 30 seconds, at least 150 |
| `MESH_OLLAMA_CONTEXT` | The context window that Ollama is asked for (`num_ctx`), 8192 by default, from 2048. It holds the prompt and the answer. CostraMesh does not send a local model more than fits, counting 3 bytes of text for a token |
| `MESH_CHAT_CONTEXT` | Characters of earlier messages that a chat reply is given, 12000 by default, from 2000 to 60000 |
| `MESH_ATTEMPT_TOKENS`, `MESH_ATTEMPT_USD` | What a limit sets aside for an attempt that nothing better is known about. Defaults 50000 and 5. See [budgets](usage.md#budgets) |
| `MESH_KEEP_HISTORY_DAYS`, `MESH_ARCHIVE_DIR` | Archive the history of accepted missions. See [data lifecycle](retention.md) |

A value of `MESH_MODEL_TIMEOUT` (1 to 3600 seconds), `MESH_OLLAMA_CONTEXT` or `MESH_CHAT_CONTEXT` outside its range stops the program at start with the name of the setting. See [what a model is sent](context.md).

A worker that starts containers controls its host's container service. Give it a separate host without other secrets, and never mount the container socket into the application containers.

## External agents

The gateway for Claude Code and Codex is part of the API and needs no extra service or variable. Workers only make outgoing requests to `/gateway/worker`, so the machine they run on opens no port. Over a network, give them an HTTPS address. The worker accepts plain HTTP only for the local computer. A proxy must allow request bodies of 5 MiB and responses of 20 MiB for files and code.

Upgrading adds schema revisions 21 and 22, which only add tables and columns, 23, which changes when seven references are checked so that a sandbox with mission tasks can be removed, 24, which adds one table and one index for [data lifecycle](retention.md), 25, which adds three tables for [usage](usage.md) and copies earlier usage into them, 26, which adds one column that names the attempt a returned file came from, 27, which adds one table for [capability checks](capabilities.md), 28, which adds two tables for [agent memory](memory.md), 29, which adds one column for [what an outside agent sees](remote-agents.md), and 30, which adds one table for [mission templates](templates.md). After a restore every worker key is revoked. [External agents](external-agents.md)

## Your own proxy

Any proxy works that forwards WebSockets, keeps the `Host` header and replaces `X-Forwarded-For` and `X-Forwarded-Proto`. Run it on the same host, keep port 8787 on loopback, set `MESH_BROWSER_ORIGINS=https://mesh.example.org`, and name the proxy's address with `--forwarded-allow-ips` or `FORWARDED_ALLOW_IPS`. [`deploy/production/Caddyfile`](../deploy/production/Caddyfile) is an example.

## Several API processes

Every process uses the same `DATABASE_URL`, vault key and settings. Any of them can answer any request, so a proxy needs no sticky sessions.

| Shared through PostgreSQL | How |
|---|---|
| Sessions | A digest of each token, with the process that holds the page. The token and the member key are not stored. A page of one process works with requests to all |
| End of a process | Each process says every 5 seconds that it is alive. After 45 seconds of silence its sessions end, and its pages connect to another one |
| Connections of one address | `MESH_CONNECTIONS_PER_ADDRESS`, 48 by default, over all processes. One process also takes at most 256 in total |
| Requests that anybody can make (create, owner actions, invitations) | `MESH_OPEN_PER_MINUTE`, 60 by default, for each address |
| Refused keys | `MESH_REFUSED_PER_MINUTE`, 240 by default, for each address. After that the address waits until the minute is over |
| Changes of the schema, housekeeping, jobs, webhooks | Locks in the database. It does not matter which process starts first |
| News for open pages | Each process looks for all its pages at once, four times a second |

What is left in one process: the open connections themselves, the memory of which address waits, and the count of how often each member and address asks (`MESH_MEMBER_WRITES`, `MESH_MEMBER_READS`, `MESH_ADDRESS_REQUESTS`). With two processes those three limits are up to twice as high.

**Stopping.** On `SIGTERM` a process first answers 503 at `/ready` for `MESH_DRAIN_SECONDS`, 0 by default, so that a load balancer stops sending visitors. Then it closes its connections with code 1012, finishes the requests it has begun and ends. Pages and the clients connect again and continue after their last message. Give Uvicorn `--timeout-graceful-shutdown 20`, and the service a longer time than both together.

**On one host.** `MESH_API_COPIES=2` in the `.env` of the production setup starts two. An update replaces them one after the other. The recovery drill stops one of two and checks that nobody notices.

**On several hosts.** Not yet done on real ones.

1. Put PostgreSQL on its own host or use a managed one. Allow only the API and worker hosts to connect, and add `?sslmode=verify-full&sslrootcert=…` to `DATABASE_URL`. Each API process needs up to 60 connections under load, so raise `max_connections` or put a pooler in session mode in between.
2. Run API containers on each host, with the port open only to the proxy. Set `FORWARDED_ALLOW_IPS` to the proxy's address, and the same `MESH_VAULT_KEY`, `MESH_BROWSER_ORIGINS`, `MESH_CREATION_CODE` and prices everywhere.
3. In the Caddyfile, list the hosts instead of the `dynamic` block, with `health_uri /ready` and `health_interval 2s`.
4. Run workers on hosts of their own.
5. Run `backup` and `doctor` on one host.

## Monitoring

`python -m doctor --watch` reports problems to `MESH_ALERT_URL`. For graphs, set `MESH_METRICS_TOKEN` (or `_FILE`) and let your monitoring read `/metrics` with `Authorization: Bearer …`. It is in the format of Prometheus and has counts for the whole installation: processes, sessions, runs by state, the age of the oldest waiting run, workers, events, refusals, database connections and size. It names no sandbox and no person.

Useful alarms: `costramesh_processes` below what you started, `costramesh_oldest_ready_run_seconds` above 600, `costramesh_database_connections` above four fifths of `costramesh_database_connections_most`, `costramesh_audit_breaks` above 0, and a jump of `costramesh_refusals`.

## Durable and process-local state

Missions, tasks, runs, messages, tool receipts, workspaces, checks, sessions and heartbeats are in PostgreSQL. WebSocket connections belong to one API process and end with it.

Federation still covers only the existing peer links. Messages, tools, workspaces, knowledge and credentials are never sent to a peer.

## Open production gates

Not done: a run on a public address, several physical hosts, a restore on a second one, an independent review of security and operations, and hours of sustained load. Do not call this version production-ready.
