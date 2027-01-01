# Runbooks

Steps for the person who runs the server. Commands are for the [production setup](deployment.md#production-setup) and run in `deploy/production`. `python -m examples.disaster` tries the ones marked **drilled** on every change. The others follow from tested parts, but nobody has done them on a real server yet.

Start every incident with the check. It names the problem in brackets.

```sh
docker compose ps
docker compose exec doctor .venv/bin/python -m doctor --url https://$NAME --backups /backups
```

| Code | Go to |
|---|---|
| `address`, `database`, `connections` | [The site does not answer](#the-site-does-not-answer) |
| `workers`, `queue` | [Work does not move](#work-does-not-move) |
| `backup`, `disk` | [Backups fail or the disk is full](#backups-fail-or-the-disk-is-full) |
| `certificate`, `tls` | [The certificate is not renewed](#the-certificate-is-not-renewed) |
| `vault-key` | [Saved credentials do not open](#saved-credentials-do-not-open) |
| `audit`, `audit-late` | [Audit records do not fit](#audit-records-do-not-fit) |
| `schema`, `restore` | [Update](#update) or [The host is gone](#the-host-is-gone) |
| `access`, `database-password`, `origins` | Stop the proxy with `docker compose stop proxy`, correct the setting, start it again |

## What you can lose

| Lost | Consequence |
|---|---|
| Everything since the newest copied backup | Lost. With the defaults that is up to 24 hours. A lower `MESH_BACKUP_HOURS` costs disk space and one full test restore each time |
| `vault_key` | Saved provider keys must be entered again. Everything else is there |
| `audit_key` | New checkpoints get a new key. Old ones are still checked with the old public key, if you noted it |
| `backup_key` | Sealed backups cannot be opened by anybody |
| The host | Restored from a copied backup. The drill needs less than a minute for a small database. A large one takes about twice as long as its backup |
| An agent's computer | Its unfinished run starts again elsewhere. Returned files are on the server |

The first line is the recovery point, the time between two copied backups. The third line is the recovery time. For less loss, use the continuous archiving of PostgreSQL or a managed database with it. CostraMesh does not set that up.

## The site does not answer

1. `docker compose logs --tail 100 proxy app db`.
2. The database is not healthy: `docker compose restart db`. The API finds it again by itself. **Drilled.** If the database does not start, do not delete its volume. Copy it first, then see [The host is gone](#the-host-is-gone).
3. The API is not healthy: `docker compose restart app`. Open pages connect again by themselves. Work that ran is taken up again.
4. `connections`: more than 80 of 100 database connections are used. Restart `app`, and report it, because that should not happen.

## Work does not move

1. `docker compose restart worker`. Calls to a model that were interrupted become "indeterminate", because nobody knows whether they were charged. A person settles them in the office. **Drilled.**
2. If agent runs wait, their own worker is not connected. See [An agent's computer is gone](#an-agents-computer-is-gone).

## Backups fail or the disk is full

1. `docker compose logs backup`. A failed backup is tried again after an hour and never replaces an older one.
2. Disk full: move old folders from `backups` to the other computer, or lower `MESH_BACKUP_KEEP`. `docker system df` shows space of old images. Do not run `docker volume prune` or `docker system prune --volumes`, because a stopped installation would lose its database.
3. Large history: see [data lifecycle](retention.md).
4. `docker compose restart backup` makes a new backup at once.

## Sealed backups

A sealed backup can be made on the server but opened only with a key that is not there. Whoever copies the backups folder, or the whole server, cannot read older states of the sandboxes from it. **Drilled.**

1. On your own computer: `python -m recovery make-key --key backup_key`. Keep `backup_key` where you keep the vault key, on two media. **Without it the backups are worthless.**
2. Put the printed line `MESH_BACKUP_RECIPIENT=…` into `.env` on the server, and `docker compose up -d backup`.
3. Copy a new backup to your computer and check it: `python -m recovery verify --archive 20260102T030405Z --key backup_key`. Repeat this every month. The server proves each backup before it is sealed, and only you can prove the sealed one.

While a backup is made, a readable copy is in the temporary volume `work` of the backup container, and is removed afterwards. Sealing hides the content. It does not prove who made a file, so restore only what comes from your own copies. Without a key, encrypt the copies yourself and limit who can read them.

## The certificate is not renewed

`docker compose logs proxy`. Usual causes are a changed DNS entry or a closed port 80. Do not delete the `certificates` volume, because authorities limit how often a name gets a new certificate.

## Saved credentials do not open

The database and `secrets/vault_key` do not belong together. Put the saved key in place, with owner 10001 and mode 400, and recreate the containers with `docker compose up -d --force-recreate app worker doctor`. **Drilled.** If the key is lost, owners enter their provider keys again.

## Audit records do not fit

`audit` means that records in the database were changed or removed by something else than CostraMesh. `audit-late` means that nobody signed new records for an hour, usually because the folder or the key cannot be read. `docker compose logs app` has the reason.

1. Do not repair the database yet. Make a backup, because it is evidence.
2. Compare it with the copies on the other computer:

   ```sh
   docker compose exec app .venv/bin/python -m audit_chain verify --copies /audit
   ```

   It names the stream, the number of the first record that does not fit, and copies whose records are missing here.
3. Find out who can reach the database besides CostraMesh. Replace the database password and, if somebody was on the host, all secrets.
4. The next checkpoint names the problem and goes on from there. The office keeps showing it.

After a restore from an older backup, `verify --copies` lists what happened after that backup. That is expected. **Drilled.**

## The host is gone

**Drilled**, with an empty second installation on one computer. You need a copied backup and the saved vault key.

1. Make sure the old host is off, or at least that its proxy and workers are stopped. Two running copies would both do the same work.
2. On the new host, get the same version of CostraMesh as before. The version is shown by `git log -1` on the old host, so note it with your backups. Run `sudo ./secrets.sh`, write `.env`, and `docker compose build`.
3. Replace `secrets/vault_key` with the saved one: `sudo install -o 10001 -m 400 vault_key secrets/vault_key`.
   Do the same with `secrets/audit_key`.
4. Copy the newest backup folder to `backups` and the audit copies to `audit`, and `sudo chown -R 10001 backups audit`.
5. Start only the database, and restore. The restore compares every table with the backup and refuses a database that is not empty. If it fails, the server will not start on that data.

   ```sh
   docker compose up -d --wait db
   docker compose run --rm --no-deps -v ./backup_key:/key:ro backup \
     .venv/bin/python -m recovery restore --archive /backups/20260102T030405Z --key /key
   ```

   Leave out `--key` and its `-v` for a backup that is not sealed. Remove `backup_key` from the server afterwards.

6. `docker compose up -d --wait`, then run the check.
7. Point the host name to the new host, and run the check from another computer.
8. Nobody can tell from a backup who lost access after it was made. **Therefore no key of a member or worker works after a restore.** Each owner opens the start page, enters name, sandbox ID and owner token under **Returning owner**, and chooses **Get a new member key**. Then they give new keys to the members and workers that should still have access. `--keep-members` leaves member keys valid. Use it only if you know that nobody was removed since the backup. Public receipts are withdrawn for the same reason, unless that option is set. Publish them again where needed.
9. Tell people that invitations are gone, running work was stopped and can be started again, and unfinished model calls are indeterminate. If the ID of an open sandbox was replaced since the backup, replace it again.

## An agent's computer is gone

1. In the office, open the agent and revoke its worker key. This works at once, also if the computer was stolen. Remove the tool's own sign-in in your Anthropic or OpenAI account.
2. After 90 seconds without a sign of life its run waits for a worker again. Results of the old computer are refused from then on.
3. On the new computer, install CostraMesh and the tool, sign in to the tool, create a new worker key in the office and start the worker. It needs nothing from the old computer. Earlier conversations of the tool are lost, so the next attempt starts from the task and the returned files.

To start the worker with its computer, use the systemd service. **Not yet tested for real.**

```sh
sudo useradd --system --create-home --home-dir /var/lib/costramesh-agent mesh-agent
sudo git clone https://github.com/SalahHassani/costramesh /opt/costramesh   # and install it as in the README
sudo install -d -m 755 /etc/costramesh
echo "MESH_URL=https://mesh.example.org" | sudo tee /etc/costramesh/claude.env
sudo install -o mesh-agent -m 400 worker-key.txt /etc/costramesh/claude.token
sudo -u mesh-agent -i claude                                      # sign in once
sudo cp /opt/costramesh/deploy/systemd/costramesh-agent@.service /etc/systemd/system/
sudo systemctl enable --now costramesh-agent@claude
journalctl -u costramesh-agent@claude -f
```

## Update

1. Read the changelog. `docker compose restart backup`, and wait for "made and verified" in its log. Copy that backup.
2. Get the new version, then `docker compose up -d --build --wait`. The API changes the database, and the worker waits for it.
3. Run the check.

To go back, the old version needs the old data: a newer database is refused. Keep the new database by renaming nothing and deleting nothing. Set a new `MESH_PROJECT` name in `.env`, stop the first installation with `docker compose --project-name costramesh down` (without `-v`), and follow [The host is gone](#the-host-is-gone) from step 5 with the old version. Work since the backup is only in the new database.

## A secret was seen by someone

| Secret | Steps |
|---|---|
| Worker key | Revoke it in the office. Create a new one |
| Member key | Revoke it in the office, which also revokes the worker keys of that person's agents. Issue a new one. `GET /security/events` shows what was done with it |
| The only coordinator's key, seen or lost | **Get a new member key** on the start page, with the owner token. The old one stops working |
| Owner token | It cannot be replaced. Move to a new sandbox and close the old one |
| Metrics token, creation code | Write a new one and recreate `app` |
| Provider key | Replace it at the provider first, then in the office |
| Database password | `docker compose exec db psql -U mesh -c '\password'`, write the new one into `secrets/database_password` and `secrets/database_url`, then `docker compose up -d --force-recreate app worker backup doctor`. The database is not reachable from outside |
| Audit key | Note the old public key and the day. Remove `secrets/audit_key`, run `./secrets.sh`, recreate `app` |
| Vault key | Replace all provider keys at the provider. Remove them in the office, put a new key in place, recreate the containers, and enter the new provider keys |
| A backup that is not sealed | It has no usable key of a member, owner or worker, and provider keys only together with the vault key. Tell the people whose work it contains |
| `backup_key` | Make a new one and make new backups. Everybody with an old backup can read it |

## Every three months

1. Restore the newest copy, from where the copies go, on a computer that is not the server.
2. Compare the time with the last time, and write both down.
3. Check who can read the copies, the vault key and the server.
