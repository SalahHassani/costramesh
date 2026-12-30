# A stronger server (M88)

## Database account

The app works as `costramesh_app`. It adds audit records and cannot change, delete or truncate them, or switch off the triggers that keep them. Sandboxes leave only through two database functions: expiry, and closing with the owner key.

- **Compose:** the `migrate` step updates the database with the owner account, then the app starts with the app account. Change both passwords before anybody else can reach the database.
- **Your own PostgreSQL:** run `DATABASE_URL=<owner> MESH_APP_DATABASE_PASSWORD=<password> python -m db_roles` after each update, then start the app and workers with `costramesh_app`. Backup, restore and the lifecycle and audit commands use the owner account. A server started with the owner account still works, without this protection.
- **Local data:** the server switches by itself. Anybody who can read the data folder can still sign in as the owner, so this protects against mistakes and injected queries, not against a taken-over computer.

## Limits

Per minute: 300 changes and 1200 reads for each member, 3000 requests for each address. Set `MESH_MEMBER_WRITES`, `MESH_MEMBER_READS` or `MESH_ADDRESS_REQUESTS` to change them.

`MESH_MEMBER_WRITES` is the only limit on changes. The database counts the accepted changes of a member in one sandbox, so all server processes share it. A plan records several changes. Each server process also counts attempts, refused ones included. A change over the limit gets HTTP 429 with `Retry-After`; on the live stream it gets an error message. The limits for reads and addresses are counted by each server process for itself.

## New vault key

`python -m vault_rotate` seals the saved provider keys with a new vault key, without typing them again. After an interruption, run it again. With `MESH_VAULT_KEY`, also set `MESH_VAULT_KEY_NEW`, then use that value as `MESH_VAULT_KEY`. Keep the old key with older backups.

## Dependencies

`.github/workflows/dependencies.yml` checks the pinned packages for known problems on every push and each week.
