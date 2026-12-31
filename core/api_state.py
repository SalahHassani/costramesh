"""What several API processes must know together: sessions, connections and refusals.

A page keeps its connection to one process, and its other requests may reach any process.
Everything here is therefore in the database. A process says every few seconds that it is
alive. The sessions of a process that stopped saying so end together.
"""

import asyncio
import hashlib
import logging
import os
import secrets
import signal
import threading
import time
from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg

LOG = logging.getLogger("costramesh.api")
SCHEMA = """
create table api_processes(
 id uuid primary key, host text not null, started timestamptz not null default clock_timestamp(),
 seen timestamptz not null default clock_timestamp());
create table api_sessions(
 digest bytea primary key, process uuid not null references api_processes on delete cascade,
 sandbox text not null, name text not null, human boolean not null, key_digest bytea,
 address bytea not null, started timestamptz not null default clock_timestamp());
create index api_session_process on api_sessions(process);
create index api_session_address on api_sessions(address);
create unlogged table request_limits(
 key bytea primary key, starts timestamptz not null, used int not null);
"""
BEAT = 5
# Longer than a pause of the database or of a busy computer, shorter than patience.
ALIVE = 45
PER_ADDRESS = 48
WINDOW = 60


FROM = f"""api_sessions s join api_processes p on p.id=s.process
  and p.seen>clock_timestamp()-interval '{ALIVE} seconds'"""


def setting(name, default):
    value = os.getenv(name) or str(default)
    if not value.isdecimal() or not 0 < int(value) < 1_000_000:
        raise ValueError(f"{name} must be a positive number.")
    return int(value)


def digest(value):
    return hashlib.sha256(value.encode()).digest()


@dataclass(frozen=True)
class Session:
    """A connected participant, as every process knows them. It holds no key."""

    sandbox_id: str
    name: str
    human: bool
    key_digest: bytes | None


class TooMany(Exception):
    """This address has too many connections or refused requests."""


class Processes:
    """This process and the sessions of all of them."""

    def __init__(self):
        self.id: UUID = uuid4()
        self.leaving = threading.Event()
        # Grows when the others gave this process up. Its pages must then connect again.
        self.lives = 0

    def beat(self, connect):
        with connect() as db:
            (new,) = db.execute(
                """insert into api_processes(id,host) values(%s,%s)
                on conflict(id) do update set seen=clock_timestamp() returning xmax=0""",
                (self.id, os.uname().nodename[:100]),
            ).fetchone()
            self.lives += new
            db.execute(
                "delete from api_processes where seen<clock_timestamp()-%s*interval '1 second'",
                (ALIVE,),
            )

    def start(self, connect):
        """A new identity for each start of the server, also inside one program."""
        self.id = uuid4()
        self.leaving.clear()
        self.beat(connect)

    def stop(self, connect):
        """Its sessions end now and not when the others notice."""
        try:
            with connect() as db:
                db.execute("delete from api_processes where id=%s", (self.id,))
        except psycopg.Error:
            LOG.warning("The end of this process was not recorded. Others will notice.")

    async def run(self, connect):
        while True:
            await asyncio.sleep(BEAT)
            try:
                await asyncio.to_thread(self.beat, connect)
            except psycopg.Error as error:
                LOG.error("PostgreSQL did not answer: %s", type(error).__name__)

    def open(self, connect, participant, address):
        """Write a session down and return its token. The token itself is not stored."""
        token = "Bearer " + secrets.token_urlsafe(32)
        most = setting("MESH_CONNECTIONS_PER_ADDRESS", PER_ADDRESS)
        place = digest("address:" + address)
        key = participant.api_key
        with connect() as db:
            # Two processes must not both take the last place of an address.
            db.execute("select pg_advisory_xact_lock(%s)", (int.from_bytes(place[:7]),))
            (count,) = db.execute(
                f"select count(*) from {FROM} where s.address=%s", (place,)
            ).fetchone()
            if count >= most:
                raise TooMany
            db.execute(
                """insert into api_sessions(digest,process,sandbox,name,human,key_digest,address)
                values(%s,%s,%s,%s,%s,%s,%s)""",
                (
                    digest(token),
                    self.id,
                    participant.sandbox_id,
                    participant.name,
                    participant.human,
                    digest(key.get_secret_value()) if key else None,
                    place,
                ),
            )
        return token

    def close(self, connect, token):
        with connect() as db:
            db.execute("delete from api_sessions where digest=%s", (digest(token),))


def find(db, token):
    """The session of a token, in whichever process its page is connected."""
    row = db.execute(
        f"select s.sandbox,s.name,s.human,s.key_digest from {FROM} where s.digest=%s",
        (digest(token or ""),),
    ).fetchone()
    return Session(*row) if row else None


class Limits:
    """Count what strangers do by address, for all processes together.

    Ordinary requests cost nothing here. Only the few addresses that need no key, and
    refused credentials, are counted. An address over its limit waits until the minute
    is over. The process remembers that, so a flood does not reach the database."""

    def __init__(self):
        self.blocked: dict[bytes, float] = {}

    def reset(self):
        self.blocked.clear()

    def waits(self, address):
        """Seconds until this address may try again."""
        until = self.blocked.get(digest("address:" + address), 0)
        return max(0, round(until - time.monotonic() + 0.5))

    def count(self, connect, address, kind, most):
        """Add one. False when it was one too many."""
        place = digest("address:" + address)
        with connect() as db:
            used, left = db.execute(
                """insert into request_limits as l(key,starts,used)
                values(%(key)s,clock_timestamp(),1) on conflict(key) do update set
                  used=case when l.starts<clock_timestamp()-%(window)s*interval '1 second'
                    then 1 else l.used+1 end,
                  starts=case when l.starts<clock_timestamp()-%(window)s*interval '1 second'
                    then clock_timestamp() else l.starts end
                returning used,%(window)s-extract(epoch from clock_timestamp()-starts)""",
                {"key": digest(f"{kind}:{address}"), "window": WINDOW},
            ).fetchone()
        if used <= most:
            return True
        if len(self.blocked) > 10_000:
            self.blocked.clear()  # Forgetting only costs a few questions again.
        self.blocked[place] = time.monotonic() + float(left)
        return False


class Rates:
    """How often one member or one address asks, in this process.

    It is kept in memory, so an ordinary request costs no database write. With several
    processes each one counts for itself, and the limit is that many times higher."""

    def __init__(self):
        self.used: dict[tuple, tuple[float, int]] = {}

    def reset(self):
        self.used.clear()

    def take(self, key, most) -> int:
        """Count one. Zero, or the seconds to wait when it was one too many."""
        now = time.monotonic()
        if len(self.used) > 20_000:
            self.used = {k: v for k, v in self.used.items() if now - v[0] < WINDOW}
        start, count = self.used.get(key, (now, 0))
        if now - start >= WINDOW:
            start, count = now, 0
        self.used[key] = (start, count + 1)
        if count < most:
            return 0
        return max(1, round(start + WINDOW - now))


def allowance(name, usual) -> int:
    value = os.getenv(name)
    return int(value) if value else usual


def member_writes() -> int:
    """The one limit on the changes of a member in a sandbox, in one minute.

    collaboration.guard counts the changes that were accepted, in the database, so all
    server processes share it. The server also counts attempts in each process, so a
    flood of refused changes waits too."""
    return allowance("MESH_MEMBER_WRITES", 300)


def drain(leaving, seconds):
    """Let a load balancer notice first that this process leaves, and stop only then.

    The first signal makes /ready answer 503. New visitors go elsewhere, and after the
    given time the server closes its connections and finishes what it has begun."""
    if not seconds or threading.current_thread() is not threading.main_thread():
        return
    before = signal.getsignal(signal.SIGTERM)
    if not callable(before):
        return

    def later(number, frame, before=before):
        if leaving.is_set():
            before(number, frame)
            return
        leaving.set()
        LOG.warning("This process stops in %s seconds.", seconds)
        timer = threading.Timer(seconds, os.kill, (os.getpid(), signal.SIGTERM))
        timer.daemon = True
        timer.start()

    signal.signal(signal.SIGTERM, later)
