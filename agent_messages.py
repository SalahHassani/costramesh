"""Addressed mission messages between agents and people, delivered between model steps.

One shared channel per sandbox lives in the conversation tables. Sending a message never
starts a run. An agent reads its pending messages when its next step is prepared.
"""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

import conversations
import knowledge_index
import planning
from access_control import protected
from agent_registry import member_is_human

SCHEMA = """
alter table conversations add column purpose text not null default 'thread'
 check(purpose in ('thread','mission'));
create unique index conversation_mission_channel on conversations(room) where purpose='mission';
create table message_envelopes(
 room bigint not null, conversation uuid not null, cursor bigint not null,
 sender uuid, run uuid, task text, audience text not null, correlation uuid not null,
 reply_to bigint, evidence jsonb not null default '[]'::jsonb,
 primary key(room,conversation,cursor),
 foreign key(room,conversation,cursor) references conversation_messages on delete cascade);
create table message_recipients(
 room bigint not null, conversation uuid not null, cursor bigint not null, agent uuid not null,
 state text not null default 'pending' check(state in ('pending','delivered','withheld')),
 run uuid, delivered timestamptz, primary key(room,conversation,cursor,agent),
 foreign key(room,conversation,cursor) references message_envelopes on delete cascade,
 foreign key(room,agent) references agents(room,id) on delete cascade);
create index message_recipient_pending on message_recipients(room,agent,cursor) where state='pending';
"""
RUN_LIMIT = 6
DELIVERY_LIMIT = 6
INBOX_LIMIT = 8
RETAINED = 5000
Text = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"\S")]


class Outgoing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Text
    audience: Literal["selected", "mission", "task", "role", "coordinator"] = "selected"
    to: list[UUID] = Field(default_factory=list, max_length=12)
    target: str = Field(default="", max_length=80)
    kind: Literal["message", "question", "finding", "handoff"] = "message"
    evidence: list[UUID] = Field(default_factory=list, max_length=8)
    reply_to: int | None = Field(default=None, ge=1, lt=2**63)

    @model_validator(mode="after")
    def check_audience(self):
        if "\x00" in self.text + self.target:
            raise ValueError("Messages cannot contain null characters.")
        if (self.audience == "selected") != bool(self.to):
            raise ValueError("Name recipients only for the selected audience.")
        if (self.audience in ("task", "role")) != bool(self.target.strip()):
            raise ValueError("Name a target only for a task or role audience.")
        return self


class Directive(Outgoing):
    """A coordinator can also give an instruction or request a progress report."""

    key: str = Field(min_length=1, max_length=100)
    task: planning.TaskKey | None = None
    kind: Literal[
        "message", "question", "finding", "handoff", "instruction", "progress_request"
    ] = "message"  # type: ignore[assignment]


class WorkerMessage(Outgoing):
    key: str = Field(min_length=1, max_length=100)
    task: planning.TaskKey | None = None


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    acknowledge: list[int] = Field(default_factory=list, max_length=DELIVERY_LIMIT)


ELIGIBLE = """g.shared and g.config->'permissions' ? 'task.execute'
  and g.config->'permissions' ? 'agent.message'"""


def channel(db, room, owner):
    row = db.execute(
        "select id from conversations where room=%s and purpose='mission'", (room,)
    ).fetchone()
    if row:
        return row[0]
    cid = uuid4()
    db.execute(
        """insert into conversations(room,id,owner,title,visibility,purpose)
        values(%s,%s,%s,'Mission channel','sandbox','mission')""",
        (room, cid, owner),
    )
    return cid


def recipients(db, room, body, sender):
    """Resolve an audience to agents whose owners allow messages in this sandbox."""
    if body.audience == "coordinator":
        return []
    chosen: tuple[str, tuple]
    if body.audience == "selected":
        chosen = "g.id=any(%s)", (list(body.to),)
    elif body.audience == "task":
        chosen = (
            """(exists(select 1 from work_tasks t where t.room=g.room and t.key=%s
                 and t.body->>'assignee'=g.id::text)
              or exists(select 1 from agent_runs r where r.room=g.room and r.task=%s
                 and r.agent=g.id and r.state not in ('completed','failed','cancelled')))""",
            (body.target, body.target),
        )
    elif body.audience == "role":
        chosen = (
            """exists(select 1 from mission_roles m where m.room=g.room and m.agent=g.id
              and lower(m.role)=lower(%s))""",
            (body.target.strip(),),
        )
    else:
        chosen = (
            """(exists(select 1 from mission_roles m where m.room=g.room and m.agent=g.id)
              or exists(select 1 from work_tasks t where t.room=g.room
                 and t.body->>'assignee'=g.id::text
                 and t.status in ('waiting','running','blocked')))""",
            (),
        )
    found = [
        row[0]
        for row in db.execute(
            f"select g.id from agents g where g.room=%s and {ELIGIBLE} and {chosen[0]} order by g.id",
            (room, *chosen[1]),
        )
        if row[0] != sender
    ]
    if body.audience == "selected" and set(found) != set(body.to):
        raise HTTPException(
            422, "A recipient is unavailable or does not accept messages."
        )
    if not found:
        raise HTTPException(422, "No agent in that audience accepts messages.")
    if len(found) > 50:
        raise HTTPException(422, "That audience is too large for one message.")
    return found


def references(db, room, evidence):
    """Attach current shared versions, so a reader can tell when a source changes."""
    result = []
    for eid in dict.fromkeys(str(item) for item in evidence):
        current = knowledge_index.current_evidence(db, room, eid)
        if not current or not current[1]:
            raise HTTPException(422, "Message evidence must be current and shared.")
        result.append({"id": eid, "version": current[0]})
    return result


def send(db, room, *, author, owner, key, body, sender=None, run=None, task=None):
    cid = channel(db, room, owner)
    previous = db.execute(
        """select m.cursor,m.text,m.kind,e.correlation,e.audience,e.reply_to,e.task
        from conversation_messages m join message_envelopes e using(room,conversation,cursor)
        where m.room=%s and m.conversation=%s and m.author=%s and m.nonce=%s""",
        (room, cid, author, key),
    ).fetchone()
    audience = body.audience + (":" + body.target.strip() if body.target else "")
    if previous:
        named = {
            row[0]
            for row in db.execute(
                "select agent from message_recipients where room=%s and conversation=%s and cursor=%s",
                (room, cid, previous[0]),
            )
        }
        if (previous[1], previous[2], *previous[4:]) != (
            body.text,
            body.kind,
            audience,
            body.reply_to,
            task,
        ) or (body.audience == "selected" and named != set(body.to)):
            raise HTTPException(409, "That message key names a different message.")
        return {
            "cursor": previous[0],
            "conversation": cid,
            "correlation": previous[3],
            "recipients": sorted(named, key=str),
        }
    if (
        task is not None
        and not db.execute(
            "select 1 from work_tasks where room=%s and key=%s", (room, task)
        ).fetchone()
    ):
        raise HTTPException(422, "The message names an unknown mission task.")
    correlation = uuid4()
    if body.reply_to is not None:
        parent = db.execute(
            """select correlation from message_envelopes
            where room=%s and conversation=%s and cursor=%s""",
            (room, cid, body.reply_to),
        ).fetchone()
        if not parent:
            raise HTTPException(422, "The message replies to an unknown message.")
        correlation = parent[0]
    agents = recipients(db, room, body, sender)
    evidence = references(db, room, body.evidence)
    cursor = conversations.append(db, room, cid, author, key, body.kind, body.text)
    db.execute(
        """insert into message_envelopes(room,conversation,cursor,sender,run,task,audience,
            correlation,reply_to,evidence) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            cid,
            cursor,
            sender,
            run,
            task,
            audience,
            correlation,
            body.reply_to,
            Jsonb(evidence),
        ),
    )
    for agent in agents:
        db.execute(
            "insert into message_recipients(room,conversation,cursor,agent) values(%s,%s,%s,%s)",
            (room, cid, cursor, agent),
        )
    db.execute(
        """delete from conversation_messages where room=%s and conversation=%s and cursor<=(
            select cursor from conversation_messages where room=%s and conversation=%s
            order by cursor desc offset %s limit 1)""",
        (room, cid, room, cid, RETAINED),
    )
    planning.event(
        db,
        room,
        task,
        author,
        "agent.message.sent",
        cursor=cursor,
        conversation=str(cid),
        message_kind=body.kind,
        audience=body.audience,
        run=str(run) if run else None,
        recipients=[str(agent) for agent in agents],
    )
    return {
        "cursor": cursor,
        "conversation": cid,
        "correlation": correlation,
        "recipients": agents,
    }


def coordinates(db, room, name):
    return db.execute(
        """select 1 from assignments a join member_keys k using(room,name)
        where a.room=%s and a.name=%s and a.human and a.role='coordinator'
          and k.expires>clock_timestamp()""",
        (room, name),
    ).fetchone()


def deliver(db, room, agent, run=None, *, acknowledged=True, held=()):
    """Read pending messages. The runtime marks them delivered in the same transaction.

    Messages that the people in `held` wrote stay pending."""
    rows = db.execute(
        """select m.cursor,m.conversation,m.author,m.kind,m.text,e.sender,e.task,e.reply_to,
            e.evidence,g.name,e.correlation
        from message_recipients r
        join message_envelopes e using(room,conversation,cursor)
        join conversation_messages m using(room,conversation,cursor)
        left join agents g on g.room=e.room and g.id=e.sender
        where r.room=%s and r.agent=%s and r.state='pending'
          and (e.sender is not null or m.author<>all(%s::text[]))
        order by r.cursor limit %s""",
        (room, agent, list(held), DELIVERY_LIMIT),
    ).fetchall()
    received = []
    for (
        cursor,
        cid,
        author,
        kind,
        text,
        sender,
        task,
        reply_to,
        evidence,
        name,
        correlation,
    ) in rows:
        trusted = sender is not None or coordinates(db, room, author)
        if acknowledged or not trusted:
            db.execute(
                """update message_recipients set state=%s,run=%s,delivered=clock_timestamp()
                where room=%s and conversation=%s and cursor=%s and agent=%s""",
                (
                    "delivered" if trusted else "withheld",
                    run,
                    room,
                    cid,
                    cursor,
                    agent,
                ),
            )
        if trusted:
            received.append(
                {
                    "cursor": cursor,
                    "from": {"type": "agent", "id": str(sender), "name": name}
                    if sender
                    else {"type": "coordinator", "name": author},
                    "kind": kind,
                    "text": text,
                    "task": task,
                    "reply_to": reply_to,
                    "correlation": str(correlation),
                    "evidence": evidence,
                }
            )
    return received


def teammates(db, room, agent):
    return [
        {
            "id": str(aid),
            "name": name,
            "role": role,
            "capabilities": tags[:8],
            **({"working_on": doing[:4]} if doing else {}),
        }
        for aid, name, role, tags, doing in db.execute(
            f"""select g.id,g.name,coalesce(m.role,''),g.config->'capabilities',
              array(select t.body->>'title' from agent_runs r join work_tasks t
                on t.room=r.room and t.key=r.task where r.room=g.room and r.agent=g.id
                and r.state in ('ready','running','waiting_for_tool') order by r.created)
            from agents g
            left join mission_roles m on m.room=g.room and m.agent=g.id
            where g.room=%s and g.id<>%s and {ELIGIBLE} order by (m.role is null),g.name,g.id limit 12""",
            (room, agent),
        )
    ]


def bound_worker(db, room, actor):
    row = db.execute(
        f"select g.id,g.owner from agents g where g.room=%s and g.worker=%s and {ELIGIBLE}",
        (room, actor),
    ).fetchone()
    if not row:
        raise HTTPException(403, "This worker has no agent that may exchange messages.")
    return row


def people_only(db, room, actor):
    if not member_is_human(db, room, actor):
        raise HTTPException(403, "Workers read messages through their own inbox.")


def routes(access):
    router = APIRouter(prefix="/runtime")

    @router.post("/messages", status_code=201)
    def post(body: Directive, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return send(
                db,
                room,
                author=actor,
                owner=actor,
                key=body.key,
                body=body,
                task=body.task,
            )

    @router.get("/messages")
    def read(
        authorization: str = Header(),
        after: int = Query(default=0, ge=0, lt=2**63),
        limit: int = Query(default=50, ge=1, le=100),
        newest: bool = False,
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            return [
                {
                    "cursor": cursor,
                    "conversation": cid,
                    "author": {"type": "agent", "id": sender, "name": name}
                    if sender
                    else {"type": "person", "name": author},
                    "kind": kind,
                    "text": text,
                    "task": task,
                    "run": run,
                    "audience": audience,
                    "correlation": correlation,
                    "reply_to": reply_to,
                    "evidence": evidence,
                    "visibility": "sandbox",
                    "recipients": states,
                    "created": created,
                }
                for cursor, cid, author, kind, text, created, sender, name, run, task, audience, correlation, reply_to, evidence, states in db.execute(
                    f"""select m.cursor,m.conversation,m.author,m.kind,m.text,m.created,e.sender,g.name,
                        e.run,e.task,e.audience,e.correlation,e.reply_to,e.evidence,
                        coalesce((select jsonb_agg(jsonb_build_object('agent',r.agent,'name',n.name,
                            'state',r.state,'delivered',r.delivered) order by n.name,r.agent)
                          from message_recipients r join agents n on n.room=r.room and n.id=r.agent
                          where r.room=e.room and r.conversation=e.conversation and r.cursor=e.cursor),
                          '[]'::jsonb)
                    from message_envelopes e join conversation_messages m using(room,conversation,cursor)
                    left join agents g on g.room=e.room and g.id=e.sender
                    where e.room=%s and e.cursor>%s order by e.cursor {"desc" if newest else "asc"} limit %s""",
                    (room, after, limit),
                )
            ]

    @router.post("/worker/messages", status_code=201)
    def worker_post(body: WorkerMessage, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            agent, owner = bound_worker(db, room, actor)
            return send(
                db,
                room,
                author=f"agent:{agent}",
                owner=owner,
                key=body.key,
                body=body,
                sender=agent,
                task=body.task,
            )

    @router.post("/worker/messages/receive")
    def worker_receive(body: Receipt, authorization: str = Header()):
        """Acknowledge earlier messages, then return the next ones for the bound agent."""
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            agent, _ = bound_worker(db, room, actor)
            db.execute(
                """update message_recipients set state='delivered',delivered=clock_timestamp()
                where room=%s and agent=%s and state='pending' and cursor=any(%s)""",
                (room, agent, body.acknowledge),
            )
            return deliver(db, room, agent, acknowledged=False)

    return router
