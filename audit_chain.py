"""Make changes to the audit records of a sandbox visible, whoever made them.

The database links every record to the one before it, in the same transaction. Signed
checkpoints hold the newest links, with a key that the database never sees. Copies go to
another folder. Somebody who controls only the database can therefore not rewrite history
unnoticed. Somebody who has the database, the key and every copy can.
"""

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from base64 import b64decode, b64encode
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from fastapi import APIRouter, Header, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import plugins
import secret_files

LOG = logging.getLogger("costramesh.audit")
FORMAT = "costramesh.audit"
VERSION = 1
# Name of a stream: its table, the field that orders it, and the field with its time.
STREAMS = {
    "events": ("work_events", "cursor", "created"),
    "security": ("security_events", "id", "at"),
    "changes": ("audit", "id", "at"),
}
ERASED = {"erased": True}
EVERY = 600
LOCK = 17680526


def link(previous, text):
    return hashlib.sha256((previous + text).encode()).hexdigest()


def sql(previous, text):
    return f"encode(sha256(convert_to({previous}||{text},'UTF8')),'hex')"


def text_function(table, at):
    """What the hash of a record covers. Empty fields are left out, so a column that a
    later revision adds changes no old hash as long as it may be empty."""
    return f"""create function audit_text(r {table}) returns text language sql stable as $$
      select jsonb_strip_nulls(to_jsonb(r)-'hash'-'payload'-'{at}'
       ||jsonb_build_object('{at}',extract(epoch from r.{at})))::text $$;"""


def chain(table, order, digest=""):
    """Link a new record. The lock makes the order of numbers the order of the chain."""
    return f"""create function chain_{
        table
    }() returns trigger language plpgsql as $$ begin
      perform 1 from rooms where id=new.room for no key update;
      new.{order} := nextval(pg_get_serial_sequence('{table}','{order}'));
      {digest}
      new.hash := {
        sql(
            f'''coalesce((select hash from {table} where room=new.room
              order by {order} desc limit 1),'')''',
            "audit_text(new)",
        )
    };
      return new;
    end $$;
    -- The name comes after stamp_event, which completes an event first.
    create trigger write_chain before insert on {table}
     for each row execute function chain_{table}();"""


def backfill(table, order):
    return f"""do $$ declare r {table}; last text := ''; at bigint; begin
      for r in select * from {table} order by room,{order} loop
       if r.room is distinct from at then last := ''; at := r.room; end if;
       last := {sql("last", "audit_text(r)")};
       update {table} set hash=last where room=r.room and {order}=r.{order};
      end loop; end $$;"""


PAYLOAD = "encode(sha256(convert_to({}::text,'UTF8')),'hex')"


def migrate(db):
    """Link what is already there. That proves only that it did not change since now."""
    db.execute("""
        alter table work_events add column digest text, add column hash text;
        alter table security_events add column hash text;
        alter table audit add column id bigint generated always as identity,
         add column hash text;
        create index audit_order on audit(room,id);
        create index work_event_task on work_events(room,task,cursor);
        alter table security_events disable trigger append_only;
        alter table audit disable trigger append_only;
    """)
    db.execute(f"update work_events set digest={PAYLOAD.format('payload')}")
    for table, order, at in STREAMS.values():
        db.execute(text_function(table, at))
        db.execute(backfill(table, order))
        digest = (
            f"new.digest := {PAYLOAD.format('new.payload')};"
            if table == "work_events"
            else ""
        )
        db.execute(chain(table, order, digest))
        db.execute(f"alter table {table} alter column hash set not null")
    db.execute("""
        alter table security_events enable trigger append_only;
        alter table audit enable trigger append_only;
        create function event_kept() returns trigger language plpgsql as $$ begin
         if tg_op='DELETE' and not exists(select 1 from rooms where id=old.room) then return old; end if;
         -- The one permitted change. The digest stays, so the chain still fits.
         if tg_op='UPDATE' and current_setting('mesh.erase',true)='on'
          and new.payload='{"erased":true}' and to_jsonb(new)-'payload'=to_jsonb(old)-'payload'
          then return new; end if;
         raise exception 'Records in work_events cannot be changed.' using errcode='42501';
        end $$;
        create trigger append_only before update or delete on work_events
         for each row execute function event_kept();
        create table audit_checkpoints(
         room bigint not null references rooms on delete cascade, number int not null,
         made timestamptz not null default clock_timestamp(), heads jsonb not null,
         statement text not null, key text, signature text, copy text,
         primary key(room,number), check((key is null)=(signature is null)));
        create trigger append_only before update or delete on audit_checkpoints
         for each row execute function append_only();
    """)


def private_key(create=False):
    """The signing key, or nothing on a server that has none."""
    configured = os.getenv("MESH_AUDIT_KEY")
    if configured:
        try:
            return Ed25519PrivateKey.from_private_bytes(
                b64decode(configured, validate=True)
            )
        except ValueError as error:
            raise ValueError("MESH_AUDIT_KEY needs 32 bytes in base64.") from error
    if os.getenv("DATABASE_URL"):
        return None
    place = Path(os.getenv("PG_LOCAL_DIR", ".data/postgres")).resolve().parent
    path = place / "audit.key"
    if create and not path.exists():
        make_key(path)
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Only the owner may read audit.key.")
    return Ed25519PrivateKey.from_private_bytes(b64decode(path.read_text().strip()))


def make_key(path):
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w") as target:
        target.write(
            b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode()
        )


def public(key):
    return b64encode(key.public_key().public_bytes_raw()).decode()


def signed(checkpoint, expected=None):
    """Whether the statement carries a valid signature, of the expected key if given."""
    key, signature = checkpoint.get("key"), checkpoint.get("signature")
    if not key or not signature or (expected and key != expected):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(b64decode(key)).verify(
            b64decode(signature), checkpoint["statement"].encode()
        )
    except (InvalidSignature, ValueError):
        return False
    return True


def start():
    return {name: {"last": 0, "hash": ""} for name in STREAMS}


def follow(db, room, after=None):
    """Recompute the chain in the database, from the start or from known links."""
    result = {}
    for name, (table, order, _) in STREAMS.items():
        known = (after or start())[name]
        payload = (
            f"digest<>{PAYLOAD.format('payload')} and payload<>'{json.dumps(ERASED)}'"
            if table == "work_events"
            else "false"
        )
        count, last, newest, broken = db.execute(
            f"""select count(*),max(id),(array_agg(hash order by id desc))[1],
             min(id) filter(where hash<>{sql("coalesce(previous,%(hash)s)", "text")} or altered)
            from (select {order} as id,hash,audit_text(t) as text,{payload} as altered,
              lag(hash) over(order by {order}) as previous
              from {table} t where room=%(room)s and {order}>%(last)s) linked""",
            {"room": room, **known},
        ).fetchone()
        result[name] = {
            "records": count,
            "last": last or known["last"],
            "hash": newest or known["hash"],
            "broken_at": broken,
        }
    return result


def heads(state):
    return {
        name: {"last": item["last"], "hash": item["hash"]}
        for name, item in state.items()
    }


def checkpoints(db, room, most=1):
    names = "number made heads statement key signature copy"
    return [
        dict(zip(names.split(), row, strict=True))
        for row in db.execute(
            f"""select {names.replace(" ", ",")} from audit_checkpoints
            where room=%s order by number desc limit %s""",
            (room, most),
        )
    ]


def present(db, room, known):
    """Streams in which the record that a checkpoint names is missing or different."""
    return [
        name
        for name, (table, order, _) in STREAMS.items()
        if known[name]["last"]
        and not db.execute(
            f"select 1 from {table} where room=%s and {order}=%s and hash=%s",
            (room, known[name]["last"], known[name]["hash"]),
        ).fetchone()
    ]


def verify(db, room, expected=None, most=1):
    """Everything that can be said about the records of a sandbox from its database.

    The newest checkpoint covers all records before it, so the page looks only at that."""
    state = follow(db, room)
    problems = [
        {"stream": name, "at": item["broken_at"], "problem": "changed"}
        for name, item in state.items()
        if item["broken_at"]
    ]
    found = checkpoints(db, room, most)
    for item in found:
        if item["signature"] and not signed(item, expected):
            problems.append({"checkpoint": item["number"], "problem": "signature"})
        if json.loads(item["statement"])["heads"] != item["heads"]:
            problems.append({"checkpoint": item["number"], "problem": "changed"})
        problems += [
            {"stream": name, "checkpoint": item["number"], "problem": "missing"}
            for name in present(db, room, json.loads(item["statement"])["heads"])
        ]
    erased, explained = db.execute(
        """select (select count(*) from work_events where room=%(room)s and payload=%(erased)s),
          (select count(distinct subject) from security_events
           where room=%(room)s and kind='event.erased')""",
        {"room": room, "erased": Jsonb(ERASED)},
    ).fetchone()
    if erased > explained:
        problems.append({"stream": "events", "problem": "erased without a record"})
    newest = found[0] if found else None
    return {
        "intact": not problems,
        "problems": problems,
        "streams": {name: item["records"] for name, item in state.items()},
        "erased": erased,
        "checkpoint": newest
        and {
            "number": newest["number"],
            "made": newest["made"],
            "signed": bool(newest["signature"]),
            "copied": bool(newest["copy"]),
            "key": newest["key"],
            # Records after it are linked, but nothing outside the database knows them.
            "covers_all": newest["heads"] == heads(state),
        },
    }


def records(db, room, after):
    """The lines of a copy. A payload stands beside the text that the hash covers."""
    for name, (table, order, _) in STREAMS.items():
        payload = "payload" if table == "work_events" else "null::jsonb"
        for number, digest, text, content in db.execute(
            f"""select {order},hash,audit_text(t),{payload} from {table} t
            where room=%s and {order}>%s order by {order}""",
            (room, after[name]["last"]),
        ):
            yield {
                "stream": name,
                "id": number,
                "hash": digest,
                "record": text,
                **({"payload": content} if content is not None else {}),
            }


def lines(db, room, after, checkpoint):
    head = {
        "format": FORMAT,
        "version": VERSION,
        "sandbox": room,
        "after": after,
        "checkpoint": checkpoint,
    }
    for item in (head, *records(db, room, after)):
        yield json.dumps(item, ensure_ascii=False) + "\n"


def write(path, content):
    """A private file that is complete or not there."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".part-")
    try:
        with os.fdopen(handle, "wb") as target:
            with gzip.open(target, "wt", encoding="utf-8") as output:
                output.writelines(content)
            target.flush()
            os.fsync(target.fileno())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def checkpoint(db, room, key, folder=None):
    """Sign the newest links, after a look at every record since the last time.

    Records that do not fit are named in the signed statement. The next checkpoint goes on
    from there, so one manipulation neither stops the watch nor disappears."""
    db.execute("select 1 from rooms where id=%s for no key update", (room,))
    last = next(iter(checkpoints(db, room)), None)
    state = follow(db, room, last and last["heads"])
    broken = {
        name: item["broken_at"] for name, item in state.items() if item["broken_at"]
    }
    known: dict = dict(last["heads"]) if last else start()
    for name in present(db, room, known):
        broken[name] = known[name]["last"]
        known[name] = start()[name]  # Go on from what is really there.
    if broken:
        LOG.error("Audit records of sandbox %s were changed: %s", room, broken)
        db.execute(
            """insert into security_events(room,kind,actor,subject)
            values(%s,'audit.broken','system:audit',%s)""",
            (room, ", ".join(f"{name} {number}" for name, number in broken.items())),
        )
        state = follow(db, room, known)
    elif last and heads(state) == last["heads"]:
        return None
    number = last["number"] + 1 if last else 1
    statement = json.dumps(
        {
            "format": FORMAT,
            "version": VERSION,
            "sandbox": room,
            "number": number,
            "made": datetime.now(UTC).isoformat(timespec="seconds"),
            "previous": link("", last["statement"]) if last else "",
            "heads": heads(state),
            **({"broken": broken} if broken else {}),
        },
        sort_keys=True,
    )
    item = {
        "number": number,
        "statement": statement,
        "key": key and public(key),
        "signature": key and b64encode(key.sign(statement.encode())).decode(),
    }
    copy = None
    if folder:
        name = f"{number:08d}-{link('', statement)[:12]}.jsonl.gz"
        try:
            write(
                place(folder, room) / name,
                lines(db, room, copied(db, room, folder), item),
            )
            copy = name
        except OSError as error:
            # The next copy starts where the last good one ended.
            LOG.error("Audit records were not copied: %s", type(error).__name__)
    db.execute(
        """insert into audit_checkpoints(room,number,heads,statement,key,signature,copy)
        values(%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            number,
            Jsonb(heads(state)),
            statement,
            item["key"],
            item["signature"],
            copy,
        ),
    )
    return {"room": room, "number": number, "copy": copy, "broken": broken}


def place(folder, room):
    return Path(folder) / f"sandbox-{room}"


def copied(db, room, folder):
    """Where the copies in this folder end. A new or emptied folder starts from nothing."""
    row = db.execute(
        """select heads,copy from audit_checkpoints where room=%s and copy is not null
        order by number desc limit 1""",
        (room,),
    ).fetchone()
    return row[0] if row and (place(folder, room) / row[1]).exists() else start()


def settings():
    """The folder for copies, and how long copies of removed sandboxes stay."""
    folder, days = (
        os.getenv("MESH_AUDIT_DIR", ""),
        os.getenv("MESH_AUDIT_KEEP_DAYS", "0"),
    )
    if not re.fullmatch(r"\d{1,5}", days):
        raise ValueError("MESH_AUDIT_KEEP_DAYS must be a number of days.")
    return Path(folder) if folder else None, int(days)


def forget(db, folder, days):
    """Remove copies of sandboxes that are gone for longer than the given days."""
    living = {str(place(folder, row[0])) for row in db.execute("select id from rooms")}
    for item in folder.glob("sandbox-*"):
        files = sorted(item.glob("*.jsonl.gz"))
        if str(item) in living or not files:
            continue
        if time.time() - max(f.stat().st_mtime for f in files) > days * 86400:
            for file in files:
                file.unlink()
            item.rmdir()


def due(db):
    # A smaller number than before is news too: somebody removed the end.
    newer = " or ".join(
        f"""coalesce((select max({order}) from {table} where room=r.id),0)
          <>coalesce((c.heads->'{name}'->>'last')::bigint,0)"""
        for name, (table, order, _) in STREAMS.items()
    )
    return [
        row[0]
        for row in db.execute(
            f"""select r.id from rooms r left join lateral (select heads from audit_checkpoints
              where room=r.id order by number desc limit 1) c on true where {newer}"""
        )
    ]


def round_(connect):
    """Checkpoints for every sandbox with news. One process does it for all."""
    folder, days = settings()
    made: list[dict] = []
    with connect() as guard:
        if not guard.execute("select pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
            return made
        guard.commit()  # Keep the lock, not a transaction.
        key = private_key(create=True)
        with connect() as db:
            rooms = due(db)
        for room in rooms:
            with connect() as db:
                if done := checkpoint(db, room, key, folder):
                    made.append(done)
        if folder and days and folder.exists():
            with connect() as db:
                forget(db, folder, days)
    return made


class Schedule:
    """Runs a round every ten minutes. A failure is reported and tried again."""

    def __init__(self):
        self.due = 0.0

    def run(self, connect):
        if time.monotonic() < self.due:
            return None
        self.due = time.monotonic() + EVERY
        try:
            return round_(connect)
        except (psycopg.Error, OSError, ValueError) as error:
            LOG.error("No audit checkpoint: %s", type(error).__name__)
            return None


def read(path):
    with gzip.open(path, "rt", encoding="utf-8") as source:
        head = json.loads(next(source, "{}"))
        if head.get("format") != FORMAT or head.get("version") != VERSION:
            raise ValueError("This is no audit copy that this version can read.")
        yield head
        for line in source:
            yield json.loads(line)


def check_file(path, expected=None):
    """Check one copy without any database. Returns its end and what is wrong with it."""
    content = read(path)
    head = next(content)
    known = {name: dict(item) for name, item in head["after"].items()}
    seen = {(name, item["last"]): item["hash"] for name, item in known.items()}
    problems, count = [], 0
    for item in content:
        name, count = item["stream"], count + 1
        fits = link(known[name]["hash"], item["record"]) == item["hash"]
        fits &= json.loads(item["record"]).get(STREAMS[name][1]) == item["id"]
        if not fits:
            problems.append(f"{name} {item['id']} does not fit the record before it")
        known[name] = {"last": item["id"], "hash": item["hash"]}
        seen[name, item["id"]] = item["hash"]
    mark = head["checkpoint"]
    if not mark:
        problems.append("no checkpoint")
    else:
        if not signed(mark, expected):
            problems.append("no valid signature" + (" of this key" if expected else ""))
        for name, item in json.loads(mark["statement"])["heads"].items():
            if seen.get((name, item["last"])) != item["hash"]:
                problems.append(f"{name} do not lead to the signed record")
    return {
        "sandbox": head["sandbox"],
        "after": head["after"],
        "records": count,
        "heads": known,
        "problems": problems,
    }


def check(path, expected=None):
    """Check one copy, or all copies in a folder and how they follow each other."""
    path = Path(path)
    if path.is_file():
        return [{"file": path.name, **check_file(path, expected)}]
    result = []
    for folder in sorted({file.parent for file in path.rglob("*.jsonl.gz")}):
        ends, begun = [start()], []
        for file in sorted(folder.glob("*.jsonl.gz")):
            try:
                item = {
                    "file": f"{folder.name}/{file.name}",
                    **check_file(file, expected),
                }
            except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
                result.append({"file": file.name, "problems": [f"unreadable: {error}"]})
                continue
            if item["after"] not in ends:
                item["problems"].append("the copy before it is missing or different")
            # Two copies that go on from the same place mean that an older database came
            # back in between. After a restore that is expected.
            item["branch"] = item["after"] in begun and item["after"] != start()
            ends.append(item["heads"])
            begun.append(item["after"])
            result.append(item)
    return result


def compare(db, folder):
    """Copies whose newest record this database does not have."""
    return [
        {"room": room, "file": file.name, "streams": missing}
        for (room,) in db.execute("select id from rooms order by id").fetchall()
        for file in sorted(place(folder, room).glob("*.jsonl.gz"))
        if (missing := present(db, room, check_file(file)["heads"]))
    ]


class Erasure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=500, pattern=r"^[^\x00]*\S[^\x00]*$")


def erase_copies(room, cursor):
    """Take the payload of one event out of every copy that this server can reach."""
    folder, _ = settings()
    changed = 0
    for path in place(folder, room).glob("*.jsonl.gz") if folder else ():
        items = list(read(path))
        hit = [
            item
            for item in items[1:]
            if item["stream"] == "events" and item["id"] == cursor
        ]
        if hit:
            hit[0]["payload"] = ERASED
            write(path, (json.dumps(item, ensure_ascii=False) + "\n" for item in items))
            changed += 1
    return changed


def routes(access):
    router = APIRouter()

    @router.get("/audit/integrity")
    def integrity(authorization: str = Header()):
        """Recompute all links of this sandbox now, and look at the newest checkpoint."""
        with access(authorization, "read") as (db, room, _):
            return verify(db, room)

    @router.get("/audit/export")
    def export(authorization: str = Header()):
        """All records in the form of a copy, which `python -m audit_chain check` reads."""
        with access(authorization, "mission.manage") as (db, room, _):
            mark = next(iter(checkpoints(db, room)), None)
            known = mark and {
                name: mark[name] for name in ("number", "statement", "key", "signature")
            }
            body = "".join(lines(db, room, start(), known))
        return Response(
            gzip.compress(body.encode()),
            media_type="application/gzip",
            headers={
                "Content-Disposition": 'attachment; filename="audit-records.jsonl.gz"',
                "Cache-Control": "no-store",
            },
        )

    @router.post("/audit/events/{cursor}/erase")
    def erase(
        cursor: str,
        body: Erasure,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        """Remove the details of one event for good. That it happened stays."""
        with access(authorization, "mission.manage") as (db, room, actor):
            plugins.owner(db, room, x_owner)
            if not re.fullmatch(r"\d{1,18}", cursor):
                raise HTTPException(404, "Event unavailable.")
            db.execute("select set_config('mesh.erase','on',true)")
            row = db.execute(
                """update work_events set payload=%s where room=%s and cursor=%s
                and payload<>%s returning kind""",
                (Jsonb(ERASED), room, int(cursor), Jsonb(ERASED)),
            ).fetchone()
            db.execute("select set_config('mesh.erase','',true)")
            if not row:
                raise HTTPException(404, "Event unavailable.")
            db.execute(
                """insert into security_events(room,kind,actor,subject)
                values(%s,'event.erased',%s,%s)""",
                (room, actor, cursor),
            )
            try:
                copies = erase_copies(room, int(cursor))
            except (OSError, ValueError) as error:
                raise HTTPException(
                    503, "The copies could not be changed, so nothing was erased."
                ) from error
            return {"erased": int(cursor), "kind": row[0], "copies": copies}

    return router


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["key", "verify", "check", "checkpoint"])
    parser.add_argument(
        "path", type=Path, nargs="?", help="New key file, data directory or copies"
    )
    parser.add_argument("--public-key", help="Accept only signatures of this key")
    parser.add_argument("--copies", type=Path, help="Compare with the copies here")
    chosen = parser.parse_args()
    if chosen.action == "key":
        if not chosen.path:
            parser.error("Name the file for the new key.")
        make_key(chosen.path)
        key = Ed25519PrivateKey.from_private_bytes(b64decode(chosen.path.read_text()))
        print("Public key: " + public(key))
        return
    if chosen.action == "check":
        if not chosen.path:
            parser.error("Name a copy or a folder with copies.")
        found = check(chosen.path, chosen.public_key)
        print(json.dumps(found, indent=1))
        if not found or any(item["problems"] for item in found):
            raise SystemExit(1)
        return
    secret_files.load()
    url = os.getenv("DATABASE_URL", "")
    if bool(url) == bool(chosen.path):
        parser.error("Set DATABASE_URL, or name the embedded data directory.")
    import recovery  # It reads the schema of all modules, so not at the top.

    if chosen.path:
        os.environ["PG_LOCAL_DIR"] = str(chosen.path)
    with recovery.local(chosen.path) if chosen.path else nullcontext(url) as address:
        if chosen.action == "checkpoint":
            print(json.dumps(round_(lambda: psycopg.connect(address)), indent=1))
            return
        with psycopg.connect(address) as db:
            db.execute("set transaction isolation level repeatable read,read only")
            result = {
                "sandboxes": {
                    room: verify(db, room, chosen.public_key, most=2**31 - 1)
                    for (room,) in db.execute(
                        "select id from rooms order by id"
                    ).fetchall()
                },
                "not_in_database": compare(db, chosen.copies) if chosen.copies else [],
            }
    print(json.dumps(result, indent=1, default=str))
    if result["not_in_database"] or any(
        not item["intact"] for item in result["sandboxes"].values()
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
