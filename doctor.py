"""Check a CostraMesh installation: settings, database, secrets, backups and its address.

Prints one line for each finding, without names or content of any sandbox, and exits
with 1 when there is a problem. With --watch it keeps checking and reports changes."""

import argparse
import json
import os
import shutil
import socket
import ssl
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import httpx
import psycopg
from cryptography.exceptions import InvalidTag
from fastapi import HTTPException
from psycopg import conninfo

import recovery
import schema
from agents import worker_status
from core import secret_files
from core.local_db import local
from security import vault, websocket_access

LOCAL = ("127.0.0.1", "::1", "localhost")
KNOWN_PASSWORDS = ("local-demo", "postgres", "password")
WAITING = 10  # minutes that shared work may wait before it counts as stuck
FREE = 0.1  # part of the disk that must stay free
CONNECTIONS = 0.8
CERTIFICATE = 0.2  # Renewal normally happens with a third of the lifetime left.


class Finding(NamedTuple):
    level: str  # "problem" needs someone, "notice" is worth knowing
    code: str
    text: str


def problem(code, text):
    return Finding("problem", code, text)


def notice(code, text):
    return Finding("notice", code, text)


def readable_files(environ=os.environ):
    """Before loading, because loading forgets where a value came from."""
    for name in (*secret_files.NAMES, *secret_files.tool_tokens(environ)):
        place = environ.get(name + "_FILE")
        if place and Path(place).exists() and Path(place).stat().st_mode & 0o077:
            yield notice(
                "secret-file", f"Other accounts can read the file in {name}_FILE."
            )


def configuration(environ=os.environ):
    url = environ.get("DATABASE_URL")
    if url:
        known = conninfo.conninfo_to_dict(url)
        host = str(known.get("host") or "")
        password = str(known.get("password") or "")
        remote = host and host not in LOCAL and not host.startswith("/")
        if password in KNOWN_PASSWORDS or (remote and password and len(password) < 16):
            yield problem(
                "database-password", "The database password is a demo value or short."
            )
    try:
        origins = websocket_access.configured_origins(
            environ.get("MESH_BROWSER_ORIGINS", "")
        )
    except ValueError as error:
        yield problem("origins", str(error))
        return
    for origin in origins:
        if origin[0] != "https" and origin[1] not in LOCAL:
            yield problem(
                "origins", "MESH_BROWSER_ORIGINS allows an address without TLS."
            )
    if any(origin[1] not in LOCAL for origin in origins) and not (
        environ.get("MESH_CREATION_CODE") or environ.get("MESH_CREATION_CODE_FILE")
    ):
        yield notice(
            "creation", "Everybody who reaches this server may create sandboxes."
        )


def number(db, query, values=()):
    return db.execute(query, values).fetchone()[0]


def credentials(db):
    """A restored database is of no use for these without its own vault key."""
    sealed = [
        (wrapped, vault.hosted_context(room))
        for room, wrapped in db.execute("select room,wrapped from credentials")
    ] + [
        (ciphertext, vault.agent_context(room, agent, provider))
        for room, agent, provider, ciphertext in db.execute(
            "select room,agent,provider,ciphertext from agent_credentials"
        )
    ]
    if not sealed:
        return
    try:
        key = vault.root_key(False)
    except HTTPException as error:
        yield problem("vault-key", str(error.detail))
        return
    closed = 0
    for data, context in sealed:
        try:
            vault.unseal(key, data, context)
        except (InvalidTag, ValueError):
            closed += 1
    if closed:
        yield problem(
            "vault-key",
            f"The vault key does not open {closed} of {len(sealed)} saved credentials.",
        )


def audit(db):
    """The watch over the audit records has to go on, and has to find nothing."""
    changed = number(
        db,
        """select count(*) from security_events where kind='audit.broken'
        and at>now()-interval '7 days'""",
    )
    if changed:
        yield problem("audit", "Audit records were changed outside of CostraMesh.")
    late = number(
        db,
        """select count(*) from rooms r where exists(select 1 from work_events e
          where e.room=r.id and e.created<now()-interval '1 hour' and e.cursor>coalesce(
            (select (c.heads->'events'->>'last')::bigint from audit_checkpoints c
             where c.room=r.id order by c.number desc limit 1),0))""",
    )
    if late:
        yield problem("audit-late", f"{late} sandboxes have no new audit checkpoint.")
    if number(
        db,
        """select count(*) from (select signature from audit_checkpoints
          order by made desc limit 1) newest where signature is null""",
    ):
        yield notice("audit-key", "Audit records are not signed. Set MESH_AUDIT_KEY.")


def database(url):
    try:
        with psycopg.connect(url, connect_timeout=5) as db:
            db.execute("set transaction read only")
            if number(db, "select to_regclass('mesh_restore_pending')"):
                yield problem(
                    "restore", "A restore did not finish. Do not use this data."
                )
                return
            if not number(db, "select to_regclass('mesh_schema')"):
                yield problem("schema", "The API has not prepared this database yet.")
                return
            revision = number(db, "select revision from mesh_schema")
            if revision != schema.VERSION:
                yield problem(
                    "schema",
                    f"The database has revision {revision}, the program {schema.VERSION}.",
                )
                return
            used = number(
                db, "select count(*) from pg_stat_activity where datname is not null"
            )
            most = number(db, "select current_setting('max_connections')::int")
            if used > most * CONNECTIONS:
                yield problem(
                    "connections", f"{used} of {most} connections are in use."
                )
            if not worker_status.capacity(db)["ready"]:
                yield problem("workers", "No background worker is alive.")
            stuck = number(
                db,
                """select count(*) from (
                  select created from generation_runs where state='queued'
                  union all select created from artifact_checks where state='queued'
                  union all select created from workspace_checks where state='queued'
                ) work where created<now()-%s*interval '1 minute'""",
                (WAITING,),
            )
            if stuck:
                yield problem(
                    "queue", f"{stuck} jobs have waited longer than {WAITING} minutes."
                )
            # An agent on someone's own computer may well be off for a while.
            waiting = number(
                db,
                """select count(*) from agent_runs where state='ready'
                and created<now()-%s*interval '1 minute'""",
                (WAITING,),
            )
            if waiting:
                yield notice(
                    "agent-runs", f"{waiting} agent runs wait for their worker."
                )
            unclear = number(
                db,
                """select (select count(*) from agent_runs where state='indeterminate')
                +(select count(*) from generation_runs where state='indeterminate')""",
            )
            if unclear:
                yield notice("unclear", f"{unclear} runs need a person to settle them.")
            yield from credentials(db)
            yield from audit(db)
    except psycopg.Error as error:
        yield problem("database", f"The database check failed: {type(error).__name__}.")


def backups(folder, hours):
    made = recovery.dated(folder) if folder.is_dir() else []
    if not made:
        yield problem("backup", "There is no finished backup.")
        return
    newest = datetime.strptime(made[-1].name, recovery.DATED).replace(tzinfo=UTC)
    if datetime.now(UTC) - newest > timedelta(hours=hours):
        yield problem("backup", f"The newest backup is older than {hours} hours.")
    if (folder / made[-1].name / "database.dump").is_file():
        yield notice(
            "backup-open", "Backups are not sealed. Set MESH_BACKUP_RECIPIENT."
        )
    disk = shutil.disk_usage(folder)
    if disk.free < disk.total * FREE:
        yield problem("disk", "Less than a tenth of the backup disk is free.")


def certificate(host, port, context):
    with (
        socket.create_connection((host, port), timeout=10) as plain,
        context.wrap_socket(plain, server_hostname=host) as secured,
    ):
        found = secured.getpeercert()
    start, end = (
        ssl.cert_time_to_seconds(found[name]) for name in ("notBefore", "notAfter")
    )
    if end - time.time() < (end - start) * CERTIFICATE:
        yield problem("certificate", "The certificate ends soon and was not renewed.")


def address(url):
    """What a stranger gets from the public address."""
    parts = urlsplit(url)
    context = ssl.create_default_context()
    try:
        with httpx.Client(verify=context, timeout=10, trust_env=False) as web:
            if web.get(url + "/ready").status_code != 200:
                yield problem("address", "The API is not ready.")
            if web.get(url + "/worker-ready").status_code != 200:
                yield problem("workers", "No background worker is alive.")
            closed = web.get(
                url + "/operations/state", headers={"Authorization": "Bearer none"}
            )
            if closed.status_code not in (401, 403):
                yield problem("access", "A wrong key was not refused.")
            if parts.scheme != "https":
                if parts.hostname not in LOCAL:
                    yield problem("tls", "The address does not use TLS.")
                return
            if "strict-transport-security" not in closed.headers:
                yield notice(
                    "tls", "The proxy does not send Strict-Transport-Security."
                )
            if parts.port in (None, 443):
                try:
                    plain = web.get(f"http://{parts.hostname}/ready")
                    if not plain.headers.get("location", "").startswith("https://"):
                        yield problem("tls", "Plain HTTP is answered without TLS.")
                except httpx.TransportError:
                    pass  # Nothing listens there, which is fine as well.
        yield from certificate(parts.hostname, parts.port or 443, context)
    except (httpx.HTTPError, OSError) as error:
        yield problem("address", f"The address check failed: {type(error).__name__}.")


def examine(chosen, early=()):
    yield from early
    yield from configuration()
    server = os.getenv("DATABASE_URL")
    if chosen.data:
        with local(chosen.data) as url:
            yield from database(url)
    elif server:
        yield from database(server)
    if chosen.backups:
        yield from backups(chosen.backups, chosen.backup_hours)
    if chosen.url:
        yield from address(chosen.url.rstrip("/"))


def send(text):
    """Tell the operator's own address. It gets the findings, never any content."""
    target = os.getenv("MESH_ALERT_URL", "")
    if not target:
        return
    try:
        httpx.post(target, json={"text": text}, timeout=10).raise_for_status()
    except httpx.HTTPError as error:
        print(f"The alert was not delivered: {type(error).__name__}", flush=True)


class Watch:
    """Report a problem that two checks in a row have seen, and its end, once each."""

    def __init__(self):
        self.last: set[str] = set()
        self.told: dict[str, str] = {}

    def see(self, findings):
        now = {f.code: f.text for f in findings if f.level == "problem"}
        lines = [
            f"Problem ({code}): {text}"
            for code, text in now.items()
            if code in self.last and code not in self.told
        ]
        self.told.update({c: t for c, t in now.items() if c in self.last})
        for code in [code for code in self.told if code not in now]:
            lines.append(f"Over ({code}): {self.told.pop(code)}")
        self.last = set(now)
        return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, nargs="?", help="Embedded data directory")
    parser.add_argument("--url", default="", help="Public address, such as https://…")
    parser.add_argument("--backups", type=Path, help="Folder of recovery rotate")
    parser.add_argument("--backup-hours", type=float, default=26)
    parser.add_argument("--watch", type=int, default=0, metavar="SECONDS")
    parser.add_argument("--json", action="store_true")
    chosen = parser.parse_args()
    early = list(readable_files())
    secret_files.load()
    if chosen.data:
        os.environ["PG_LOCAL_DIR"] = str(chosen.data)
    if chosen.data and os.getenv("DATABASE_URL"):
        parser.error("Name the embedded data directory or set DATABASE_URL, not both.")
    if not (chosen.data or os.getenv("DATABASE_URL") or chosen.url):
        parser.error("Nothing to check. Set DATABASE_URL or give --url.")
    watch = Watch()
    while chosen.watch:
        lines = watch.see(examine(chosen, early))
        if lines:
            print("\n".join(lines), flush=True)
            send("CostraMesh\n" + "\n".join(lines))
        time.sleep(max(chosen.watch, 10))
    findings = list(examine(chosen, early))
    if chosen.json:
        print(json.dumps([finding._asdict() for finding in findings]))
    else:
        for finding in findings:
            print(f"{finding.level}: {finding.text} ({finding.code})")
        if not findings:
            print("No problems found.")
    return int(any(finding.level == "problem" for finding in findings))


if __name__ == "__main__":
    raise SystemExit(main())
