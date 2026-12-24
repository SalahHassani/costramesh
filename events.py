"""The durable events of a sandbox: what one looks like, how to read them after a cursor,
and how every API process learns at once that there are new ones.

The table is the only record. A notice between processes carries no content, so a lost one
delays an event and never loses it.
"""

import asyncio
import logging
import threading
import time
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

import psycopg
from fastapi import APIRouter, Header, HTTPException, Query

VERSION = 1
CHANNEL = "mesh_news"
MOST = 100  # events in one answer
SCHEMA = f"""
-- Events belong to a sandbox. Some of them happen before it has a mission.
alter table work_events drop constraint work_events_room_fkey,
 add constraint work_events_room_fkey foreign key(room) references rooms on delete cascade,
 add column version smallint not null default {VERSION},
 add column mission integer, add column source text, add column source_kind text
  check(source_kind in ('person','agent','system'));
create function stamp_event() returns trigger language plpgsql as $$ begin
 -- Whoever writes an event holds the sandbox until the end. A cursor is taken only after
 -- that, so a reader who has passed one can never miss an earlier event.
 perform 1 from rooms where id=new.room for no key update;
 new.cursor := nextval('work_events_cursor_seq');
 new.version := {VERSION};
 new.mission := (select revision from primary_missions where room=new.room);
 new.source := coalesce(nullif(current_setting('mesh.actor',true),''),
  case when new.actor like 'system:%' then new.actor else 'system' end);
 new.source_kind := case when new.source='system' or new.source like 'system:%' then 'system'
  when new.source like 'agent:%' then 'agent'
  when exists(select 1 from assignments where room=new.room and name=new.source and not human)
   then 'agent' else 'person' end;
 return new;
end $$;
create trigger stamp_event before insert on work_events
 for each row execute function stamp_event();
create function tell_processes() returns trigger language plpgsql as $$ begin
 perform pg_notify('{CHANNEL}',r.invite) from rooms r
  where r.id=(case when tg_table_name='rooms' then to_jsonb(new)->>'id'
   else coalesce(to_jsonb(new),to_jsonb(old))->>'room' end)::bigint;
 return null;
end $$;
create trigger tell_processes after insert on work_events
 for each row execute function tell_processes();
create trigger tell_processes after insert on messages
 for each row execute function tell_processes();
create trigger tell_processes after insert on task_events
 for each row execute function tell_processes();
create trigger tell_processes after update on rooms for each row
 when (old.board_version is distinct from new.board_version or old.expires>new.expires)
 execute function tell_processes();
-- A revoked member's page ends now and not at its next regular look.
create trigger tell_processes after update on member_keys for each row
 when (old.digest is distinct from new.digest) execute function tell_processes();
create trigger tell_revoked after delete on member_keys
 for each row execute function tell_processes();
"""
# Cursors are numbers of one database. A restore starts a new history, and a reader that
# names the history it read from is told to read again instead of skipping new work.
HISTORY = """
create table mesh_history(epoch uuid not null);
insert into mesh_history values(gen_random_uuid());
"""


def history(db):
    return str(db.execute("select epoch from mesh_history").fetchone()[0])


def identity(cursor, at):
    """The name of an event that lasts. The sandbox ID in `id` changes when it is rotated.
    A restored database that goes on uses the same numbers at other times."""
    return str(uuid5(NAMESPACE_URL, f"costramesh:event:{cursor}:{at.timestamp()}"))


# Where the details of an event can be read. The event itself stays small.
REFERENCES = {
    "run": "/runtime/runs/{}",
    "workspace": "/projects/workspaces/{}",
    "agent": "/agents/{}/contract",
    "entry": "/knowledge/{}/versions",
    "record": "/shared-memory/{}",
    "conversation": "/conversations/{}/messages",
}


COLUMNS = "cursor,version,task,actor,source,source_kind,mission,kind,payload,created"


def envelope(sandbox, row):
    cursor, version, task, actor, source, kind, mission, event, payload, at = row
    known = source or (
        actor if actor.startswith(("agent:", "system:")) else None
    )  # Events from before revision 34 name only whose work it was.
    return {
        "schema": version,
        "id": f"{sandbox}:{cursor}",
        "event_id": identity(cursor, at),
        "cursor": cursor,
        "sandbox": sandbox,
        "kind": event,
        "actor": actor,
        "source": {
            "kind": kind or (known.split(":")[0] if known else "unknown"),
            "name": known or actor,
        },
        "mission": mission,
        "task": task,
        "run": payload.get("run"),
        "created": at,
        "payload": payload,
        "references": [
            {"type": name, "id": payload[name], "url": url.format(payload[name])}
            for name, url in REFERENCES.items()
            if payload.get(name)
        ],
    }


def after(db, room, cursor, most=MOST, task="", kind=""):
    """Events in the order in which they happened, for one sandbox."""
    sandbox = db.execute("select invite from rooms where id=%s", (room,)).fetchone()[0]
    return [
        envelope(sandbox, row)
        for row in db.execute(
            f"""select {COLUMNS} from work_events where room=%(room)s and cursor>%(cursor)s
             and (%(task)s='' or task=%(task)s)
             and (%(kind)s='' or kind=%(kind)s or starts_with(kind,%(kind)s||'.'))
            order by cursor limit %(most)s""",
            {"room": room, "cursor": cursor, "task": task, "kind": kind, "most": most},
        )
    ]


def newest(db, room):
    return db.execute(
        "select coalesce(max(cursor),0) from work_events where room=%s", (room,)
    ).fetchone()[0]


class News:
    """Hear in this process what any process has written, through one connection.

    It is only a reason to look. Pages and waiting requests also look by themselves, so
    they stay correct while this connection is lost.
    """

    PROBE, SILENT = 20, 60

    def __init__(self):
        self.changes: Counter[str] = Counter()
        self.waiting: dict[str, set[asyncio.Event]] = {}
        self.heard = 0.0
        self.halt = threading.Event()

    @property
    def live(self):
        """Whether notices really arrive. A pooler in between may swallow them."""
        return time.monotonic() - self.heard < self.SILENT

    def start(self, connect):
        self.halt = threading.Event()
        self.heard, self.waiting = 0.0, {}
        self.loop = asyncio.get_running_loop()
        self.thread = threading.Thread(
            target=self.follow, args=(connect, self.halt), daemon=True, name="news"
        )
        self.thread.start()

    def stop(self):
        self.halt.set()
        self.thread.join(5)
        self.heard = 0.0

    def follow(self, connect, halt):
        pause = 1
        while not halt.is_set():
            try:
                with connect() as db:
                    db.autocommit = True
                    db.execute(f"listen {CHANNEL}")
                    asked = None
                    while not halt.is_set():
                        if not asked or time.monotonic() - asked > self.PROBE:
                            with connect() as other:
                                other.execute("select pg_notify(%s,'')", (CHANNEL,))
                            asked = time.monotonic()
                        for notice in db.notifies(timeout=0.5, stop_after=1):
                            pause = 1
                            self.tell(notice.payload)
            except psycopg.Error as error:
                self.heard = 0.0
                logging.getLogger(__name__).warning(
                    "News from other processes stopped: %s", type(error).__name__
                )
                halt.wait(pause)
                pause = min(pause * 2, 30)

    def tell(self, sandbox):
        if not self.live:
            # Something may have happened while nobody listened, so everybody looks.
            self.loop.call_soon_threadsafe(self.wake, None)
        self.heard = time.monotonic()
        if sandbox:
            self.loop.call_soon_threadsafe(self.wake, sandbox)

    def wake(self, sandbox):
        for name in [sandbox] if sandbox else list(self.waiting):
            self.changes[name] += 1
            for event in self.waiting.get(name, ()):
                event.set()

    async def wait(self, sandbox, seconds):
        """Sleep until something happened in this sandbox, or the time is over."""
        event = asyncio.Event()
        self.waiting.setdefault(sandbox, set()).add(event)
        try:
            await asyncio.wait_for(event.wait(), seconds)
        except TimeoutError:
            pass
        finally:
            self.waiting[sandbox].discard(event)
            if not self.waiting[sandbox]:
                del self.waiting[sandbox]


news = News()
LOOK = 2


def routes(access, session):
    router = APIRouter()

    def read(authorization, cursor, limit, task, kind, known):
        with access(authorization, "read") as (db, room, _):
            last = newest(db, room)
            # A restored database can be older than the reader. Start again then, because
            # new events would otherwise get numbers that the reader believes to know.
            current = history(db)
            reset = cursor > last or bool(known and known != current)
            found = after(db, room, 0 if reset else cursor, limit + 1, task, kind)
        more, found = len(found) > limit, found[:limit]
        return {
            "schema": VERSION,
            "events": found,
            "cursor": found[-1]["cursor"] if more else last,
            "more": more,
            "reset": reset,
            "history": current,
        }

    @router.get("/events")
    async def events(
        authorization: str = Header(),
        after: int = Query(default=0, ge=0, lt=2**63),
        limit: int = Query(default=MOST, ge=1, le=MOST),
        task: str = Query(default="", max_length=64),
        kind: str = Query(default="", max_length=64, pattern=r"^[a-z_.]*$"),
        seconds: float = Query(default=0, ge=0, le=30),
        history: str = Query(default="", max_length=36),
    ):
        """All events after a cursor. With seconds, wait that long for the first one."""
        until = time.monotonic() + seconds
        member = await asyncio.to_thread(session, authorization)
        if not member:
            raise HTTPException(401)
        while True:
            known = news.changes[member.sandbox_id]
            answer = await asyncio.to_thread(
                read, authorization, after, limit, task, kind, history
            )
            left = until - time.monotonic()
            if answer["events"] or answer["reset"] or left <= 0:
                return answer
            after = answer["cursor"]
            if known == news.changes[member.sandbox_id]:
                await news.wait(member.sandbox_id, min(LOOK, left))

    return router
