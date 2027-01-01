"""Who can chat and who takes tasks, why nobody answers, and tasks made from a message."""

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from agents import chat_turns
from core import api_state

SCHEMA = """
create table chat_tasks(
 room bigint not null references rooms on delete cascade, task text not null,
 message bigint not null, agent text not null, primary key(room,task));
"""


def roster(db, room):
    """One entry for each agent: what it can do and whether it is there."""
    found: dict = {}

    def entry(name):
        return found.setdefault(
            name,
            {
                "name": name,
                "chat": False,
                "tasks": None,
                "state": "offline",
                "problem": "",
            },
        )

    connected = {
        name
        for (name,) in db.execute(
            f"""select s.name from {api_state.FROM} join rooms r on r.invite=s.sandbox
            where r.id=%s and not s.human""",
            (room,),
        )
    }
    # An assistant that joined by address asks now and then and keeps no connection.
    connected |= {
        name
        for (name,) in db.execute(
            """select name from mcp_seen where room=%s
            and seen>now()-interval '5 minutes'""",
            (room,),
        )
    }
    state = chat_turns.state(db, room)
    for (name,) in db.execute(
        "select name from assignments where room=%s and not human order by name",
        (room,),
    ).fetchall():
        item = entry(name)
        item["chat"] = True
        if name in connected:
            item["state"] = "busy" if state and state["holder"] == name else "ready"
    for name, agent, seen, busy in db.execute(
        """select a.name,a.id::text,
          exists(select 1 from gateway_workers w where w.room=a.room and w.agent=a.id
            and w.heartbeat>clock_timestamp()-interval '45 seconds'),
          exists(select 1 from agent_runs x where x.room=a.room and x.agent=a.id and x.state='running')
        from agents a where a.room=%s and a.shared and a.config->>'provider'='external'""",
        (room,),
    ).fetchall():
        item = entry(name)
        item["tasks"] = agent
        item["agent"] = agent
        item["contained"] = not db.execute(
            """select 1 from gateway_workers w where w.room=%s and w.agent=%s::uuid
            and w.details->'environment'->>'isolation'='none'""",
            (room, agent),
        ).fetchone()
        if seen:
            item["state"] = "busy" if busy or item["state"] == "busy" else "ready"
    for name, problem in db.execute(
        "select name,problem from connect_codes where room=%s and problem<>'' order by expires",
        (room,),
    ).fetchall():
        if name in found and found[name]["state"] == "offline":
            found[name]["problem"] = problem
    return list(found.values())


def why(state, agents):
    """Why a message gets no answer now, with the one thing that fixes it."""
    chatting = [a for a in agents if a["chat"]]
    if not chatting:
        return {"reason": "No agent here can chat.", "fix": "add"}
    if state and state["mode"] == "quiet":
        return {"reason": "The chat is set to Quiet.", "fix": "everyone"}
    if state and state["mode"] == "only":
        only = next((a for a in chatting if a["name"] == state["only_agent"]), None)
        if not only or only["state"] == "offline":
            return {
                "reason": f"Only {state['only_agent']} may answer, and it is offline.",
                "fix": "everyone",
            }
    if all(a["state"] == "offline" for a in chatting):
        problem = next((a["problem"] for a in chatting if a["problem"]), "")
        return {
            "reason": problem or f"{chatting[0]['name']} is offline.",
            "fix": "connect",
            "agent": chatting[0]["name"],
        }
    if state and state.get("day_used", 0) >= state.get("daily_limit", 1):
        return {"reason": "The chat limit of today is reached.", "fix": "limit"}
    if state and state["used"] >= state["turn_limit"]:
        return {"reason": "The turn limit is reached.", "fix": "write"}
    if state and state["stopped"]:
        return {"reason": "You stopped the discussion.", "fix": "write"}
    return None


class Linked(BaseModel):
    task: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    message: int = Field(ge=1)
    agent: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")


def routes(access):
    router = APIRouter(prefix="/chat")

    @router.get("/agents")
    def agents(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _name):
            found = roster(db, room)
            return {"agents": found, "why": why(chat_turns.state(db, room), found)}

    @router.get("/tasks")
    def tasks(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _name):
            return [
                dict(
                    zip(
                        ("task", "message", "agent", "title", "status"),
                        row,
                        strict=True,
                    )
                )
                for row in db.execute(
                    """select c.task,c.message,c.agent,w.body->>'title',w.status
                    from chat_tasks c join work_tasks w on w.room=c.room and w.key=c.task
                    where c.room=%s order by c.message desc limit 100""",
                    (room,),
                )
            ]

    @router.post("/tasks", status_code=201)
    def link(body: Linked, authorization: str = Header()):
        """Remember which message a task came from, so that the chat shows its result."""
        with access(authorization, "mission.manage") as (db, room, _name):
            if not db.execute(
                "select 1 from work_tasks where room=%s and key=%s", (room, body.task)
            ).fetchone():
                raise HTTPException(404, "No such task.")
            db.execute(
                """insert into chat_tasks(room,task,message,agent) values(%s,%s,%s,%s)
                on conflict do nothing""",
                (room, body.task, body.message, body.agent),
            )
        return {"linked": True}

    return router
