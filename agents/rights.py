"""Agents start with few rights: more are given for an hour at most, and one button stops
every agent. Only people change rights. A text in a chat or a task changes nothing."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from agents import chat_turns
from core.work_records import event
from security import passkeys

SCHEMA = """
create table temp_rights(
 room bigint not null, agent uuid not null, permission text not null, until timestamptz not null,
 primary key(room,agent,permission),
 foreign key(room,agent) references agents(room,id) on delete cascade);
"""


class Grant(BaseModel):
    permission: Literal[
        "conversation.reply",
        "knowledge.read",
        "knowledge.publish",
        "task.execute",
        "task.plan",
        "task.delegate",
        "task.review",
        "agent.message",
        "memory.recall",
        "memory.keep",
        "memory.verify",
    ]
    minutes: int = Field(default=60, ge=1, le=60)


def expire(db, room=None):
    """Take back every right whose time is over. The new revision also ends the use of
    the right by a run that is in progress."""
    gone = db.execute(
        """delete from temp_rights where until<=clock_timestamp() and (%s::bigint is null or room=%s)
        returning room,agent,permission""",
        (room, room),
    ).fetchall()
    for where, agent, permission in gone:
        db.execute(
            """update agents set revision=revision+1,
              config=jsonb_set(config,'{permissions}',(config->'permissions')-%s::text)
            where room=%s and id=%s""",
            (permission, where, agent),
        )
    return len(gone)


def temporary(db, room):
    return {
        (str(agent), permission): until
        for agent, permission, until in db.execute(
            "select agent,permission,until from temp_rights where room=%s and until>clock_timestamp()",
            (room,),
        )
    }


def routes(access, session, store):
    router = APIRouter()

    def person(authorization):
        found = session(authorization)
        if not found or not found.human:
            raise HTTPException(403, "A person has to do this.")
        return found

    @router.post("/agents/{agent}/grant", status_code=201)
    def grant(agent: UUID, body: Grant, authorization: str = Header()):
        found = person(authorization)
        with access(authorization, "studio.write") as (db, room, actor):
            passkeys.require(db, room, actor, found.key_digest)
            row = db.execute(
                "select config->'permissions' ? %s from agents where room=%s and id=%s and owner=%s",
                (body.permission, room, agent, actor),
            ).fetchone()
            if not row:
                raise HTTPException(
                    404, "Only the owner of the agent can give it rights."
                )
            temp = (str(agent), body.permission) in temporary(db, room)
            if row[0] and not temp:
                raise HTTPException(409, "The agent has this right already.")
            db.execute(
                """insert into temp_rights values(%s,%s,%s,clock_timestamp()+%s*interval '1 minute')
                on conflict(room,agent,permission) do update set until=excluded.until""",
                (room, agent, body.permission, body.minutes),
            )
            if not row[0]:
                db.execute(
                    """update agents set revision=revision+1,
                      config=jsonb_set(config,'{permissions}',(config->'permissions')||to_jsonb(%s::text))
                    where room=%s and id=%s""",
                    (body.permission, room, agent),
                )
            event(
                db,
                room,
                None,
                actor,
                "agent.right.given",
                agent=str(agent),
                permission=body.permission,
                minutes=body.minutes,
            )
        return {"minutes": body.minutes}

    @router.post("/stop-all")
    def stop_all(authorization: str = Header()):
        """End every turn and run, and give no agent further work until a person says so."""
        person(authorization)
        with access(authorization, "post") as (db, room, actor):
            role = db.execute(
                "select role,security from assignments a join rooms r on r.id=a.room where room=%s and name=%s",
                (room, actor),
            ).fetchone()
            if role[1] == "key" and role[0] != "coordinator":
                raise HTTPException(403, "Only a coordinator can stop all agents.")
            db.execute(
                "insert into chat_turns(room) values(%s) on conflict do nothing",
                (room,),
            )
            chat_turns.save(
                db,
                room,
                mode="quiet",
                only_agent=None,
                holder=None,
                stopped=True,
                once=False,
                hello=False,
            )
            db.execute(
                "update agents set paused=true where room=%s and shared", (room,)
            )
            if db.execute(
                "update primary_missions set halted=true where room=%s returning room",
                (room,),
            ).fetchone():
                event(db, room, None, actor, "mission.halted")
        return {"stopped": True}

    return router
