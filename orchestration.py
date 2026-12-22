"""Model-generated mission proposals and capability-aware team dispatch."""

import json
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import agent_actions
import agent_runs
import coordination
import generation
import planning
from coding import protected
from context_builder import Context

SCHEMA = """
create table mission_planning_requests(
 room bigint not null, id uuid not null, actor text not null, nonce text not null,
 generation uuid not null, agent uuid not null, mission_revision int not null,
 auto_accept boolean not null, proposal uuid,
 primary key(room,id), unique(room,actor,nonce), unique(room,generation),
 foreign key(room,generation) references generation_runs(room,id) on delete cascade,
 foreign key(room,proposal) references plan_proposals(room,id));
"""


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=80)
    planner: UUID
    auto_accept: bool = False
    allow_provider: bool = False


class PlanOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rationale: str = Field(max_length=4000, pattern=r"\S")
    tasks: list[planning.Task] = Field(min_length=1, max_length=12)


class TeamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=32)
    tasks: list[planning.TaskKey] = Field(min_length=1, max_length=12)
    agents: list[UUID] = Field(min_length=1, max_length=12)
    tools: set[agent_actions.ToolName] = Field(default_factory=set)
    allow_provider: bool = False
    publish_findings: bool = False
    max_steps: int = Field(default=6, ge=2, le=12)


def request_state(db, room, key, actor):
    row = db.execute(
        """select q.id,q.agent,q.auto_accept,q.proposal,g.id,g.state,g.route,g.receipt
        from mission_planning_requests q join generation_runs g on g.room=q.room and g.id=q.generation
        where q.room=%s and q.nonce=%s and q.actor=%s""",
        (room, key, actor),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "agent": row[1],
        "auto_accept": row[2],
        "proposal": row[3],
        "generation": generation.record(row[4:]),
    }


def team_metadata(db, room):
    return [
        {
            "id": str(aid),
            "name": name,
            "capabilities": config["capabilities"],
            "languages": config["languages"],
        }
        for aid, name, config in db.execute(
            """select id,name,config from agents where room=%s and shared
               and config->'permissions' ? 'task.execute' order by name,id limit 30""",
            (room,),
        )
    ]


def private_thread(db, room, actor, agent):
    row = db.execute(
        """select g.conversation from mission_planning_requests p join generation_runs g
            on g.room=p.room and g.id=p.generation
            where p.room=%s and p.actor=%s and p.agent=%s limit 1""",
        (room, actor, agent),
    ).fetchone()
    if row:
        return row[0]
    cid = uuid4()
    db.execute(
        """insert into conversations(room,id,owner,title,visibility)
        values(%s,%s,%s,'Mission planning','private')""",
        (room, cid, actor),
    )
    db.execute(
        "insert into conversation_agents(room,conversation,agent) values(%s,%s,%s)",
        (room, cid, agent),
    )
    return cid


def enqueue_plan(db, room, actor, body):
    previous = request_state(db, room, body.key, actor)
    if previous:
        if (
            previous["agent"] != body.planner
            or previous["auto_accept"] != body.auto_accept
        ):
            raise HTTPException(409, "The planning key is already in use.")
        return previous
    mission = planning.mission(db, room)
    if (
        not mission
        or mission["mode"] == "manual"
        or (body.auto_accept and mission["mode"] != "automatic")
    ):
        raise HTTPException(409, "Set a hybrid or automatic mission before planning.")
    row = db.execute(
        """select config,revision from agents where room=%s and id=%s and owner=%s
            and shared and config->'permissions' ? 'task.plan'""",
        (room, body.planner, actor),
    ).fetchone()
    if not row:
        raise HTTPException(403, "Use your own shared agent with planning permission.")
    config, revision = row
    if db.execute(
        """select 1 from mission_planning_requests p join generation_runs g
            on g.room=p.room and g.id=p.generation
            where p.room=%s and p.actor=%s and g.state in ('queued','running')""",
        (room, actor),
    ).fetchone():
        raise HTTPException(409, "A mission planning request is already in progress.")
    cid = private_thread(db, room, actor, body.planner)
    packet = {
        "objective": mission,
        "team": team_metadata(db, room),
        "existing_tasks": [
            {"key": item["key"], "title": item["title"], "status": item["status"]}
            for item in planning.task_rows(db, room)[:40]
        ],
    }
    context = Context(
        "Propose a new dependency-ordered task graph for the supplied workplace objective. "
        "Return a single JSON object with rationale and tasks, following this schema: "
        + json.dumps(PlanOutput.model_json_schema())
        + " Use existing task keys for existing dependencies, and new keys for new work. "
        "Specify a measurable completion criterion for each task. Assign an agent only if its "
        "listed capabilities and languages match. Do not copy example roles or invent agent IDs. "
        + config["instructions"]
        + "\n"
        + config["rules"],
        [{"role": "user", "content": json.dumps(packet, ensure_ascii=False)}],
        [],
    )
    request = generation.Request(
        key="mission:" + body.key,
        agent=body.planner,
        allow_external=body.allow_provider,
        preference="quality",
    )
    queued = generation.enqueue(
        db, room, cid, actor, request, config, revision, context, intent="mission_plan"
    )
    rid = uuid4()
    db.execute(
        """insert into mission_planning_requests(room,id,actor,nonce,generation,agent,mission_revision,auto_accept)
        values(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            rid,
            actor,
            body.key,
            queued["id"],
            body.planner,
            mission["revision"],
            body.auto_accept,
        ),
    )
    planning.event(
        db,
        room,
        None,
        actor,
        "mission.planning.queued",
        run=str(rid),
        agent=str(body.planner),
    )
    return request_state(db, room, body.key, actor)


def publish_plan(db, room, generation_id, text):
    row = db.execute(
        """select id,actor,mission_revision,auto_accept,agent from mission_planning_requests
           where room=%s and generation=%s""",
        (room, generation_id),
    ).fetchone()
    if not row:
        raise ValueError("Planning request unavailable.")
    rid, actor, revision, auto_accept, planner = row
    mission = planning.mission(db, room)
    if not mission or mission["revision"] != revision:
        raise ValueError("The objective changed before the plan arrived.")
    output = PlanOutput.model_validate_json(agent_actions.document(text))
    existing = {item["key"] for item in planning.task_rows(db, room)}
    ordered = coordination.order_tasks(output.tasks, existing)
    known = {agent["id"] for agent in team_metadata(db, room)}
    if any(item.assignee and str(item.assignee) not in known for item in ordered):
        raise ValueError("An assignment references an unavailable agent.")
    if auto_accept:
        coordination.accept_tasks(db, room, actor, ordered)
    state = "accepted" if auto_accept else "pending"
    proposal = uuid4()
    db.execute(
        """insert into plan_proposals(room,id,actor,nonce,mission_revision,body,state)
           values(%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            proposal,
            actor,
            "planner:" + str(rid),
            revision,
            Jsonb(output.model_dump(mode="json")),
            state,
        ),
    )
    db.execute(
        "update mission_planning_requests set proposal=%s where room=%s and id=%s",
        (proposal, room, rid),
    )
    planning.event(
        db,
        room,
        None,
        actor,
        "plan.proposed",
        proposal=str(proposal),
        state=state,
        agent=str(planner),
    )
    return str(proposal)


def recommendations(db, room, actor, task, allowed_agents=None, allow_provider=True):
    mission = planning.mission(db, room)
    options = []
    for aid, name, config, has_credential, active, successes in db.execute(
        """select a.id,a.name,a.config,c.agent is not null,
            (select count(*) from agent_runs r where r.room=a.room and r.agent=a.id
                and r.state in ('ready','running','waiting_for_tool')),
            (select count(*) from agent_runs r where r.room=a.room and r.agent=a.id and r.state='completed')
        from agents a left join agent_credentials c on c.room=a.room and c.agent=a.id
        where a.room=%s and a.owner=%s and a.shared and a.config->'permissions' ? 'task.execute'
          and a.config->>'provider'<>'external'""",
        (room, actor),
    ):
        if allowed_agents is not None and aid not in allowed_agents:
            continue
        if task.get("assignee") and str(aid) != task["assignee"]:
            continue
        provider = config["provider"]
        if not allow_provider and provider != "deterministic":
            continue
        if provider in ("openai", "anthropic") and not has_credential:
            continue
        if not agent_runs.match(config, task, mission):
            continue
        options.append(
            {
                "agent": aid,
                "name": name,
                "provider": provider,
                "active_runs": active,
                "completed_runs": successes,
            }
        )
    return sorted(
        options,
        key=lambda row: (row["active_runs"], -row["completed_runs"], str(row["agent"])),
    )


def enqueue_team(db, room, actor, body):
    mission = planning.mission(db, room)
    if not mission or mission["mode"] == "manual":
        raise HTTPException(
            409, "Choose a hybrid or automatic mission before assigning a team."
        )
    result = []
    for task_key in dict.fromkeys(body.tasks):
        nonce = f"team:{body.key}:{task_key}"
        prior = db.execute(
            "select id from agent_runs where room=%s and actor=%s and nonce=%s",
            (room, actor, nonce),
        ).fetchone()
        if prior:
            result.append(agent_runs.present(agent_runs.load(db, room, prior[0])))
            continue
        item = agent_runs.task(db, room, task_key)
        candidates = recommendations(
            db, room, actor, item, set(body.agents), body.allow_provider
        )
        if not candidates or item["status"] != "waiting":
            raise HTTPException(
                409, f"No authorized agent is available for {task_key}."
            )
        candidate = candidates[0]
        if not item["assignee"]:
            payload = {**item, "assignee": candidate["agent"]}
            planning.save_task(db, room, actor, planning.Task.model_validate(payload))
        request = agent_runs.Start.model_validate(
            {
                **body.model_dump(exclude={"tasks", "agents"}),
                "key": nonce,
                "task": task_key,
            }
        )
        result.append(agent_runs.create(db, room, actor, request))
    return result


def routes(access):
    router = APIRouter(prefix="/runtime")

    @router.post("/plans", status_code=202)
    def plan(body: PlanRequest, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return enqueue_plan(db, room, actor, body)

    @router.get("/plans/{key}")
    def plan_status(key: str, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            state = request_state(db, room, key, actor)
            if not state:
                raise HTTPException(404)
            return state

    @router.get("/tasks/{task}/candidates")
    def candidates(task: planning.TaskKey, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return recommendations(db, room, actor, agent_runs.task(db, room, task))

    @router.post("/team", status_code=202)
    def team(body: TeamRequest, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return enqueue_team(db, room, actor, body)

    return router
