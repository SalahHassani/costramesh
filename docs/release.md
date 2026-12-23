# Local release and operations

[Open the local report](http://127.0.0.1:8787/release) · [Install](../README.md) · [Mission guide](missions.md) · [Trust model](design/m3.md) · [Governance](../CONTRIBUTING.md)

The local preview uses one application process on Linux with PostgreSQL schema revision 26. Clients use chat protocol 0.1 and the notice extension v1. The dashboard shows live readiness alongside historical M4 results.

## Storage decision

Keep shared state, event history and immutable file versions in PostgreSQL behind server.StorageBackend. There is one authority for grant checks and ordered replay. The embedded and external database modes use the same schema. The preview limits uploads to 5 MiB each, 50 MiB and 500 versions per room. Preview rooms initially last seven days. Persistent protected sandboxes stay open until the owner closes them. These limits bound a single room, not total disk consumption. The operator can see the data.

Per-device storage makes replay dependent on device availability. A hybrid store adds cross-store cleanup, backup and authorization work. Replicating histories to every client complicates revocation. None is needed for the measured fixture. Revisit object storage if retained attachment bytes dominate database size, restore misses its objective or the room limit increases. Compare database plus backup storage, download traffic, restore time and staffing cost before migrating. No cloud pricing or production cost was measured.

## Compatibility and evidence

| Surface | Local result | Scope |
|---|---|---|
| Ubuntu-compatible Linux x86-64, Python 3.12, embedded PostgreSQL 16.2 | Exercised | Single app process and local disk |
| [WebSocket 0.1](../spec/v0.1.md) | Passed | Join, Unicode, mentions, duplicate key, cursor resume, room isolation |
| [Notice v1](../spec/missions.md) | Passed | Conflict, stale revision, cross-room rejection, exact draft, digest, zero calls |
| Python and TypeScript SDKs | Passed | Local Python and Node 26.15.0, including protected jobs and signatures |
| MCP and A2A | Passed local examples | Fixture peers only |
| Browser | Passed Chromium | Desktop and narrow viewport |
| PostgreSQL via Compose | Pending local verification | Podman could not establish its user namespace. CI includes a Compose smoke test |
| Independent team or separate host | Pending | No external certification or second-host recovery result |

The [wire client](../examples/conformance.mjs) uses Node fetch and WebSocket directly without importing either SDK. It was authored here. A second team still needs to implement a client from the [versioned vectors](../spec/fixtures-v0.1.json) and specifications alone. For another server, expose its test instance on loopback port 8787 with the same readiness and disposable-room APIs. Run the probe and record its version, failures and resolved incompatibilities. Never submit production credentials to a fixture.

## Historical M4 measurements

Provisional objectives chosen before the drill were at least 20 requests/s and p95 below 250 ms with eight simultaneous readers, plus a verified restore within 60 seconds with no lost snapshot data in the checked inventory. These are engineering targets for a small demo.

The read probe holds 16 connected sessions, warms each client, then uses subsets of them in one room. Each active client performs 20 sequential HTTP reads of ten messages. No model calls, writes or artificial delays occur during the timed reads. Throughput includes thread setup. p95 uses nearest rank.

| Readers | Requests | Requests/s | p95 ms | Errors |
|---:|---:|---:|---:|---:|
| 1 | 20 | 63.3 | 18.4 | 0 |
| 4 | 80 | 128.2 | 44.0 | 0 |
| 8 | 160 | 126.1 | 79.9 | 0 |
| 16 | 320 | 124.6 | 157.9 | 0 |

Throughput flattened after four readers while latency increased. Each socket holds a connection and HTTP reads also acquire the room lock. Do not extrapolate to production. Measure concurrent writes, large rooms, memory pressure, long runs and tail latency across hosts before changing pooling or lock strategy.

The second recovery drill used one synthetic 1 MiB pseudo-random file, one protected mission, one message, an approved outbound request and an accepted reader job. PostgreSQL produced a 1,234,168-byte archive. Restore to a new directory on this machine took 1.698 seconds including verification and shutdown. The pre-reconciliation inventory matched. The restored job and approval were cancelled. A corrupt archive was rejected. An inventory mismatch left a database that the application refused to start. The inventory covers file content digests and version identifiers, mission projections and message history. It does not independently compare every database table. Changes after the snapshot are outside this result.

## Upgrade and rollback

1. Stop writers and disconnect clients. Keep the previous application revision and dependency pins. Save a database backup and independently protect the vault root key if configured. Use a private operator directory outside the checkout.
2. Run the new application with the same database configuration. Startup serializes schema work with a transaction advisory lock. The old unversioned schema becomes revision 1. Revision 2 adds room replay and owner mission indexes. Allow downtime for index creation. Newer revisions fail closed.
3. Check `GET /ready` for HTTP 200 and the current schema revision, 26. Run the wire probe on a disposable instance and compare representative files and receipts. Reconnect clients using their last processed cursors. Socket authorizations are process-local.
4. For rollback, stop the new service. The additive indexes are compatible with M3. To remove them on the embedded profile, run `python -m recovery rollback-indexes .data/postgres` before restarting M3. Only revision 2 is accepted. Starting M4 again reapplies revision 2. For revision 3 and later, use a separately verified pre-upgrade backup before running an older server. For data corruption use a separately verified restore instead.

The upgrade example exports only Python source from commit 9ab8ea5 into a temporary directory, creates a protected room through that version's API, then compares file and mission inventory after migration and repeated setup. Use a full clone. No published v0.4 tag is assumed.

## Backup and recovery drill

These commands are for an embedded database, with DATABASE_URL unset. Use the activated project environment. Choose unused paths. Both archive and restore target creation refuse existing directories. Stop the application first. Keep archive and target outside the source data directory.

```sh
python -m recovery backup .data/postgres --archive "$HOME/mesh-drill/snapshot-01"
python -m recovery restore "$HOME/mesh-drill/restored-01" --archive "$HOME/mesh-drill/snapshot-01"
PG_LOCAL_DIR="$HOME/mesh-drill/restored-01" python -m uvicorn server:app --host 127.0.0.1 --port 8788
```

- The dump and inventory use the same exported PostgreSQL snapshot. The archive is sensitive and unencrypted. Store it encrypted at rest with limited access. The checksum detects damage. Only restore trusted archives from a controlled source. A database dump can execute SQL during restoration.
- A restore imports into an unused cluster, validates the snapshot and reconciles stale work before enabling startup. If verification fails, keep the target offline and retry from a verified archive into a different directory.
- On M5 and later, peer enrollments are cleared and must be recreated. Invitations are removed, active file grants and outbound requests invalidated, reader jobs cancelled and expired rooms purged. Reconcile provider receipts and outstanding holds separately. Check revocations since the snapshot and rotate affected member keys before allowing traffic. An old backup can reintroduce old credentials. Preserve vault.key separately and restore it privately beside the new data directory only when necessary. Avoid sharing its parent with other installations.
- Drill against isolated synthetic data before handling real backups. The [data lifecycle](retention.md) page has the retention rules and a backup policy. Without continuous WAL archiving, the latest usable snapshot determines potential data loss.
- With `DATABASE_URL` set, `backup`, `rotate` and `restore` use that PostgreSQL server. A backup can run while people work. A restore needs an empty database and the same steps follow it. `rotate` makes a dated backup, proves it with a full restore into a temporary database and only then removes the oldest. [Runbooks](runbooks.md) Keep one app process until sessions are shared, use a dedicated database and restrict network access. No Helm or production deployment is certified.

## Reproduce

Run the [README checks](../README.md#verify). The recovery drill is also available separately with `python -m pytest -qs tests/test_release.py`. Use `python -m examples.upgrade` for the M3 baseline, `node examples/conformance.mjs` for protocol checks and `python -m examples.load` for the read benchmark. The live probes create disposable rooms and close them on normal completion.

## M24 local release checks

The mission workspace uses schema revision 10. New embedded backups verify digests and row counts for the durable workspace before applying restore safety rules. Restores also accept the earlier format. Save the vault key separately. Restore retires invitations and pending applications, fences work leases and cancels queued tools. Queued or interrupted hosted replies are indeterminate after restore because the source installation may have dispatched them after the snapshot.

The verification suite includes a provider-free three-agent mission with dependency ordering, language and technology matching, shared evidence retrieval, and a human review inbox. Mocked provider contracts cover routing and usage. The browser checks exercise two independent sessions and a mobile mission setup. The execution profile covers text replies and sandboxed integer tools. Public deployment, arbitrary repository execution, live quality and spending measurements, and second-host disaster recovery remain open release gates.


## M31 worker and restore checks

Use [worker deployment](deployment.md) to start the API and worker against the same database. Verify both readiness endpoints before accepting work. A restored environment starts with no worker liveness records and requires fresh heartbeats. Verify archived state, reconcile externally dispatched work and check [the acceptance coverage](verification.md) before widening deployment.
