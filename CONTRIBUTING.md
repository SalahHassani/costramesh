# Contributing

Use the [local setup and verification commands](README.md#verify) with synthetic data. Keep Python dependencies pinned: what the server runs with in `requirements.txt`, test tools in `requirements-dev.txt`. Put a new module in the folder it belongs to, see [how the code is arranged](docs/architecture.md). A new file at the top goes into both `Dockerfile` and the `.dockerignore` allowlist. Include tests for changed behavior and document API, permissions or migration changes alongside the implementation.

[The architecture audit](docs/design/m13.md) describes the module boundaries. [Protocol specifications](README.md#documentation) document the wire contracts.

- Scope access, lookups and writes to the authenticated sandbox. Recheck grants and permissions before persisting a result from external work.
- Serialize room writes and commit state with its event. Release the database lock before network calls and waits. Reads take no lock, see [the order of locks](docs/design/m45.md#order-of-locks).
- Keep chat, tasks, conversations, missions and peers on their own cursors. Replays read stored state. Deduplicate commands before repeating effects.
- Keep credentials, logs, database files and recovery archives outside Git.

See [security boundaries and reporting](docs/security.md) for private disclosure and [release operations](docs/release.md) for upgrades and recovery.
