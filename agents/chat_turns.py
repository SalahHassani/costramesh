"""Whose turn it is in the sandbox chat, so that nobody has to type @names.

The server alone decides. No model is used. The rules apply once an agent that takes turns
has joined a sandbox (capability "turns"), or once a person changes the chat switch.
Rooms without either behave as before. Every change runs under the sandbox lock, so two
turns can never exist at once."""

import re
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from core import api_state

SCHEMA = """
create table chat_turns(
 room bigint primary key references rooms on delete cascade,
 mode text not null default 'everyone' check(mode in ('everyone','only','quiet')),
 only_agent text, turn_limit int not null default 6 check(turn_limit between 1 and 20),
 holder text, since timestamptz, grant_no bigint not null default 0,
 used int not null default 0, stopped boolean not null default false,
 once boolean not null default false, hello boolean not null default false,
 last text, note text not null default '', tried text[] not null default '{}');
create table chat_agents(
 room bigint references rooms on delete cascade, name text,
 about text not null default '', joined timestamptz not null default clock_timestamp(),
 primary key(room,name));
"""
# Chat answers use the agents' plans, so each sandbox has a limit for a day.
DAILY = """alter table chat_turns add column daily_limit int not null default 100
  check(daily_limit between 0 and 10000), add column day date, add column day_used int not null default 0;"""
# One agent answers by default. "team" lets all agents discuss, and named agents wait here.
WAITING = """alter table chat_turns drop constraint chat_turns_mode_check,
  add constraint chat_turns_mode_check check(mode in ('everyone','team','only','quiet')),
  add column waiting text[] not null default '{}';"""
# Modes in which another agent may take over from one that cannot answer.
OPEN = ("everyone", "team")
# A holder that says nothing for this long loses the turn.
SILENT = 60
COLUMNS = "mode,only_agent,turn_limit,holder,grant_no,used,stopped,once,hello,last,note,tried,daily_limit,day_used,waiting"


def state(db, room, lock=False):
    row = db.execute(
        f"""select {COLUMNS.replace("day_used", "case when day=current_date then day_used else 0 end")},coalesce(clock_timestamp()-since>interval '{SILENT} seconds',false)
        from chat_turns where room=%s"""
        + (" for update" if lock else ""),
        (room,),
    ).fetchone()
    return dict(zip(COLUMNS.split(",") + ["silent"], row, strict=True)) if row else None


def online(db, room, also=None):
    """Turn taking agents that are connected now, in the order in which they first came."""
    return [
        name
        for (name,) in db.execute(
            f"""select a.name from chat_agents a join rooms r on r.id=a.room
            where a.room=%s and (a.name=%s or exists(select 1 from {api_state.FROM}
              where s.sandbox=r.invite and s.name=a.name and not s.human))
            order by a.joined,a.name""",
            (room, also),
        )
    ]


def save(db, room, **values):
    """Change the row. Every new turn gets a new number, so an agent acts on it once."""
    if "holder" in values:
        values["note"] = values.get("note", "")
    sets = [f"{name}=%s" for name in values]
    if values.get("holder"):
        sets += ["since=clock_timestamp()", "grant_no=grant_no+1"]
    db.execute(
        f"update chat_turns set {','.join(sets)} where room=%s",
        (*values.values(), room),
    )


def named(text, names, at_only=False):
    """The first of the names that the text addresses, as a whole word."""
    return next(iter(addressed(text, names, at_only)), None)


def addressed(text, names, at_only=False):
    """All the names that the text addresses, in the order in which it does."""
    mark = "@" if at_only else "@?"
    found = [
        (match.start(), name)
        for name in names
        if (
            match := re.search(
                rf"(?<![\w-]){mark}{re.escape(name)}(?![\w-])", text, re.IGNORECASE
            )
        )
    ]
    return [name for _, name in sorted(found)]


def words(text):
    return set(re.findall(r"[^\W\d_]{4,}", text.casefold()))


def best(db, room, names, text):
    """The agent whose own description shares the most words with the message."""
    asked = words(text)
    scores = [
        (len(asked & words(about)), name)
        for name, about in db.execute(
            "select name,about from chat_agents where room=%s and name=any(%s) order by joined",
            (room, names),
        )
    ]
    top = max(scores, key=lambda s: s[0], default=(0, None))
    return top[1] if top[0] else None


def joined(db, room, name, about):
    """An agent that comes for the first time gets one turn to say what it can do."""
    db.execute(
        "insert into chat_turns(room) values(%s) on conflict do nothing", (room,)
    )
    new = db.execute(
        """insert into chat_agents(room,name,about) values(%s,%s,%s)
        on conflict(room,name) do nothing returning 1""",
        (room, name, about),
    ).fetchone()
    if not new:
        if about:
            db.execute(
                "update chat_agents set about=%s where room=%s and name=%s",
                (about, room, name),
            )
        return
    current = state(db, room)
    if not current["holder"] and current["mode"] != "quiet":
        save(db, room, holder=name, hello=True, once=True)


def person_wrote(db, room, text):
    current = state(db, room, lock=True)
    if not current:
        return
    here = online(db, room)
    # "@Claude" still reaches an agent for one message, also in Quiet and Only.
    direct = named(text, here, at_only=True)
    holder, once = direct, bool(direct)
    if not holder and current["mode"] == "only":
        holder = current["only_agent"] if current["only_agent"] in here else None
    elif not holder and current["mode"] in OPEN:
        working = current["holder"] if not current["hello"] else None
        holder = (
            named(text, here)
            or (working if working in here else None)
            or best(db, room, here, text)
            or (current["last"] if current["last"] in here else None)
            or (here[0] if here else None)
        )
    # Everyone who was named answers, one after the other. A plain name counts only
    # where any agent may answer.
    asked = addressed(text, here, at_only=bool(direct) or current["mode"] not in OPEN)
    waiting = [name for name in asked if name != holder] if holder else []
    note = "" if holder or current["mode"] == "quiet" else "nobody"
    # The same holder keeps its number: it reads this message with the others.
    if current["day_used"] >= current["daily_limit"]:
        holder, once, note, waiting = None, False, "daily", []
    values = {
        "used": 0,
        "stopped": False,
        "once": once,
        "hello": False,
        "tried": [],
        "note": note,
        "waiting": waiting,
    }
    if holder == current["holder"] and holder and not current["hello"]:
        save(db, room, **values)
        db.execute(
            "update chat_turns set since=clock_timestamp() where room=%s", (room,)
        )
    else:
        save(db, room, holder=holder, **values)


def unread(db, room, read):
    """Whether a person wrote something that this agent had not read when it answered."""
    return bool(
        read is not None
        and db.execute(
            """select 1 from messages m join assignments a using(room,name)
            where m.room=%s and m.id>%s and a.human limit 1""",
            (room, read),
        ).fetchone()
    )


def refusal(db, room, name, takes_turns, turn=None):
    """Why this agent may not write now, or nothing."""
    current = state(db, room, lock=True)
    if not current:
        return None
    mine = current["holder"] == name
    # An answer from before Stop must not pass as the answer to a later message.
    if turn is not None and turn != current["grant_no"]:
        return "That turn is over."
    if mine and current["once"]:
        return None
    if current["stopped"]:
        return "A person stopped the discussion. Wait for the next message."
    if current["mode"] == "quiet":
        return "The chat is set to Quiet."
    if current["mode"] == "only" and name != current["only_agent"]:
        return f"Only {current['only_agent']} answers now."
    if current["day_used"] >= current["daily_limit"]:
        return "The chat limit of today is reached."
    if current["used"] >= current["turn_limit"]:
        return "The turn limit is reached. Wait for a person."
    # Older agents wait for a mention and know no turns. The limits above still hold.
    if takes_turns and not mine:
        return "It is not your turn."
    return None


def agent_wrote(db, room, name, text, read=None):
    current = state(db, room, lock=True)
    if not current:
        return
    if current["hello"] and current["holder"] == name:
        save(db, room, holder=None, hello=False, once=False)
        return
    again = current["holder"] == name and unread(db, room, read)
    used = current["used"] + 1
    db.execute(
        """update chat_turns set day=current_date,
        day_used=case when day=current_date then day_used+1 else 1 end where room=%s""",
        (room,),
    )
    today = current["day_used"] + 1
    after, waiting = None, [n for n in current["waiting"] if n != name]
    if current["holder"] and current["holder"] != name:
        # An older agent that answered a mention does not take the turn of another one.
        over = used >= current["turn_limit"] or today >= current["daily_limit"]
        values = {"holder": None, "once": False} if over else {}
        save(db, room, used=used, last=name, waiting=[] if over else waiting, **values)
        return
    others = [n for n in online(db, room) if n != name]
    waiting = [n for n in waiting if n in others]
    once = current["once"]
    if used >= current["turn_limit"] or today >= current["daily_limit"]:
        waiting = []
    elif again:
        after = name
    elif waiting:
        after, waiting = waiting[0], waiting[1:]
    elif others and not once and current["mode"] == "team":
        order = online(db, room, also=name)
        rest = order[order.index(name) + 1 :] + order[: order.index(name)]
        after = named(text, others) or rest[0]
    elif not once and current["mode"] == "everyone":
        # One answer is enough, unless it asks another agent for more.
        after = named(text, others, at_only=True)
    else:
        once = False
    once = bool(after and once and current["mode"] != "team")
    save(
        db,
        room,
        holder=after,
        used=used,
        once=once,
        last=name,
        tried=[],
        waiting=waiting,
    )


def passed(db, room, name, turn=None, read=None, failed=False):
    """The holder gives the turn up. A person who still waits is offered the next agent."""
    current = state(db, room, lock=True)
    if not current or current["holder"] != name:
        return
    if turn is not None and turn != current["grant_no"]:
        return
    after, note, tried = None, "", current["tried"]
    waiting = [n for n in current["waiting"] if n in online(db, room) and n != name]
    if not failed and unread(db, room, read):
        after = name
    elif waiting:
        after, waiting = waiting[0], waiting[1:]
    elif current["used"] == 0 and not current["hello"]:
        note = "failed" if failed else "passed"
        tried = [*tried, name]
        rest = [n for n in online(db, room) if n not in tried]
        if rest and current["mode"] in OPEN and not current["once"]:
            after, note = rest[0], ""
    save(
        db,
        room,
        holder=after,
        hello=False,
        once=bool(after and current["once"]),
        note=note,
        tried=tried,
        waiting=waiting,
    )


def expired(db, room, current):
    return bool(
        current
        and current["holder"]
        and (current["silent"] or current["holder"] not in online(db, room))
    )


def move_on(db, room):
    """Give the turn of a silent or absent agent to the next one that did not try yet."""
    current = state(db, room, lock=True)
    if not expired(db, room, current):
        return
    tried = [*current["tried"], current["holder"]]
    rest = [n for n in online(db, room) if n not in tried]
    waiting = [n for n in current["waiting"] if n in rest]
    if current["hello"]:
        rest, waiting = [], []
    elif waiting:
        rest = waiting
    elif current["mode"] not in OPEN:
        rest = []
    save(
        db,
        room,
        holder=rest[0] if rest else None,
        note="" if rest or current["hello"] else "nobody",
        once=bool(waiting and current["once"]),
        waiting=waiting[1:],
        hello=False,
        tried=tried,
    )


def view(db, room):
    """What pages and agents may know about the chat."""
    current = state(db, room)
    if not current:
        return None
    keys = (
        "mode",
        "only_agent",
        "turn_limit",
        "holder",
        "grant_no",
        "used",
        "stopped",
        "hello",
        "note",
        "daily_limit",
        "day_used",
    )
    return {**{k: current[k] for k in keys}, "agents": online(db, room)}


class Settings(BaseModel):
    mode: Literal["everyone", "team", "only", "quiet"] | None = None
    only: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    limit: int | None = Field(default=None, ge=1, le=20)
    daily: int | None = Field(default=None, ge=0, le=10000)


class Turn(BaseModel):
    """Which turn an agent means, and the last message it has read."""

    turn: int | None = Field(default=None, ge=0)
    read: int | None = Field(default=None, ge=0, lt=2**63)
    failed: bool = False


def routes(access, session, changed):
    router = APIRouter()

    def person(authorization):
        found = session(authorization)
        if not found or not found.human:
            raise HTTPException(403, "A person has to do this.")

    @router.get("/chat")
    def read(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _name):
            return view(db, room) or {}

    @router.post("/chat/settings")
    def settings(cmd: Settings, authorization: str = Header()):
        person(authorization)
        with access(authorization, "post") as (db, room, _name):
            db.execute(
                "insert into chat_turns(room) values(%s) on conflict do nothing",
                (room,),
            )
            current = state(db, room, lock=True)
            values: dict = {}
            mode = cmd.mode or current["mode"]
            if cmd.mode:
                only = cmd.only if cmd.mode == "only" else None
                if cmd.mode == "only" and not only:
                    raise HTTPException(422, "Name the agent.")
                values.update(mode=mode, only_agent=only, waiting=[])
                holder = current["holder"]
                if mode == "quiet" or mode == "only" and holder != only:
                    values.update(holder=None, once=False, hello=False)
            if cmd.limit:
                values["turn_limit"] = cmd.limit
            if cmd.daily is not None:
                values["daily_limit"] = cmd.daily
            if values:
                save(db, room, **values)
            result = view(db, room)
        changed(authorization)
        return result

    @router.post("/chat/stop")
    def stop(authorization: str = Header()):
        person(authorization)
        with access(authorization, "post") as (db, room, _name):
            if state(db, room, lock=True):
                save(
                    db,
                    room,
                    holder=None,
                    stopped=True,
                    once=False,
                    hello=False,
                    waiting=[],
                )
            result = view(db, room) or {}
        changed(authorization)
        return result

    @router.post("/chat/pass")
    def give_up(cmd: Turn | None = None, authorization: str = Header()):
        cmd = cmd or Turn()
        with access(authorization, "post") as (db, room, name):
            passed(db, room, name, cmd.turn, cmd.read, cmd.failed)
        changed(authorization)
        return {"passed": True}

    @router.post("/chat/working")
    def working(cmd: Turn | None = None, authorization: str = Header()):
        """An agent that is still at work keeps its turn."""
        turn = cmd.turn if cmd else None
        with access(authorization, "post") as (db, room, name):
            held = db.execute(
                """update chat_turns set since=clock_timestamp() where room=%s and holder=%s
                and (%s::bigint is null or grant_no=%s) returning 1""",
                (room, name, turn, turn),
            ).fetchone()
        return {"mine": bool(held)}

    return router
