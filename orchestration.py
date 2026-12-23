"""Model-generated mission proposals and capability-aware team dispatch."""

import json
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import agent_actions
import agent_runs
import capabilities
import coordination
import generation
import handover
import planning
import scheduling
import teamwork
import tool_catalog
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
    goal: scheduling.Goal = "balanced"
    external: agent_runs.External = Field(default_factory=agent_runs.External)


class Reassignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: UUID
    version: int = Field(ge=1)
    allow_provider: bool = False
    note: str = Field(default="", max_length=1000)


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


WORKERS = """left join lateral (
    select bool_or(l.live) as online,coalesce(sum(w.slots) filter(where l.live),0)::int as slots,
      (array_agg(w.runtime order by w.heartbeat desc nulls last))[1] as runtime,
      max(w.heartbeat) as seen
    from gateway_workers w join gateway_credentials gc on gc.room=w.room and gc.id=w.credential
    cross join lateral (select gc.revoked is null and gc.expires>clock_timestamp()
      and w.heartbeat>clock_timestamp()-interval '45 seconds' as live) l
    where w.room=a.room and w.agent=a.id) w on true"""


def registry(db, room, owner=None):
    """Every agent that can execute tasks, described the same way for every runtime."""
    result = []
    for row in db.execute(
        f"""select a.id,a.name,a.owner,a.config,a.paused,c.agent is not null,w.online,w.slots,
            w.runtime,w.seen,
            exists(select 1 from gateway_credentials k where k.room=a.room and k.agent=a.id
              and k.revoked is null and k.expires>clock_timestamp()),
            count(r.id) filter(where r.state in ('ready','running','waiting_for_tool')),
            count(r.id) filter(where r.state='completed'),
            count(r.id) filter(where r.state='failed')
        from agents a left join agent_credentials c on c.room=a.room and c.agent=a.id {WORKERS}
        left join agent_runs r on r.room=a.room and r.agent=a.id
        where a.room=%s and (%s::text is null or a.owner=%s) and a.shared
          and a.config->'permissions' ? 'task.execute'
        group by a.room,a.id,a.name,a.owner,a.config,a.paused,c.agent,w.online,w.slots,w.runtime,w.seen
        order by a.name,a.id""",
        (room, owner, owner),
    ):
        config, outside = row[3], row[3]["provider"] == "external"
        ready = (
            row[10]
            if outside
            else row[5] or config["provider"] in ("deterministic", "ollama")
        )
        result.append(
            {
                "agent": row[0],
                "name": row[1],
                "owner": row[2],
                "provider": config["provider"],
                "runtime": (row[8] or config.get("tool") or "external")
                if outside
                else "native",
                "capabilities": config["capabilities"],
                "languages": config["languages"],
                "permissions": config["permissions"],
                "paused": row[4],
                "configured": bool(ready),
                "online": bool(row[6]) if outside else bool(ready),
                "last_seen": row[9],
                "slots": row[7] if outside else 1,
                "active_runs": row[11],
                "completed_runs": row[12],
                "failed_runs": row[13],
            }
        )
    return result


def team_metadata(db, room):
    return [
        {
            "id": str(item["agent"]),
            "name": item["name"],
            "runtime": item["runtime"],
            "available": item["online"] and not item["paused"],
            "capabilities": item["capabilities"],
            "languages": item["languages"],
        }
        for item in registry(db, room)[:30]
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


def recommendations(
    db,
    room,
    actor,
    task,
    allowed_agents=None,
    allow_provider=True,
    goal: scheduling.Goal = "balanced",
    runs=None,
):
    """Agents that may take a task: reachable first, then by what earlier runs measured."""
    mission = planning.mission(db, room)
    options = [
        item
        for item in registry(db, room, actor)
        if item["configured"]
        and not item["paused"]
        and (allowed_agents is None or item["agent"] in allowed_agents)
        and (not task.get("assignee") or str(item["agent"]) == task["assignee"])
        and (allow_provider or item["provider"] == "deterministic")
        and (not task.get("runtimes") or item["runtime"] in task["runtimes"])
        and agent_runs.match(item, task, mission)
        and not capabilities.unmet(db, room, item["agent"], task.get("requires"))
    ]
    if runs is None:
        runs = scheduling.history(db, room)
    return scheduling.rank(options, task, runs, goal)


def enqueue_team(db, room, actor, body):
    mission = planning.mission(db, room)
    if not mission or mission["mode"] == "manual":
        raise HTTPException(
            409, "Choose a hybrid or automatic mission before assigning a team."
        )
    result = []
    runs = scheduling.history(db, room)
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
            db,
            room,
            actor,
            item,
            set(body.agents),
            body.allow_provider,
            body.goal,
            runs,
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
                **body.model_dump(exclude={"tasks", "agents", "goal"}),
                "key": nonce,
                "task": task_key,
                **({"tools": []} if candidate["provider"] == "external" else {}),
            }
        )
        planning.event(
            db,
            room,
            task_key,
            actor,
            "task.scheduled",
            agent=str(candidate["agent"]),
            goal=body.goal,
            reason=candidate["reason"],
            considered=[
                {"agent": str(item["agent"]), "score": item["score"]}
                for item in candidates
            ],
        )
        team = sorted(str(agent) for agent in body.agents)
        result.append(agent_runs.create(db, room, actor, request, team=team))
    return result


def reassign(
    db,
    room,
    run,
    agent,
    reason,
    actor,
    allow_provider=False,
    settled=False,
    parts=None,
):
    """Give the task to another agent of the same owner, with its open code workspace."""
    settings, outside = run["settings"], run["settings"].get("runtime") == "external"
    if run["state"] == "running" and not outside and not settled:
        raise HTTPException(409, "Pause this run before moving its task.")
    packet = handover.pack(db, room, run, reason, parts)
    if run["state"] in agent_runs.ACTIVE:
        agent_runs.close_step(db, room, run, "cancelled", {"reason": reason})
        agent_runs.set_task_state(db, room, run, "waiting")
        agent_runs.transition(db, room, run, "cancelled", reason=reason)
    elif run["state"] == "failed":
        agent_runs.set_task_state(db, room, run, "waiting")
    else:
        raise HTTPException(409, "Only unfinished or failed work can move.")
    config = db.execute(
        "select config from agents where room=%s and id=%s and owner=%s and shared",
        (room, agent, run["actor"]),
    ).fetchone()
    if not config or agent == run["agent"]:
        raise HTTPException(422, "Choose another shared agent of the same owner.")
    item = agent_runs.task(db, room, run["task"])
    planning.save_task(
        db,
        room,
        run["actor"],
        planning.Task.model_validate({**item, "assignee": agent}),
    )
    db.execute(
        "update workspaces set agent=%s where room=%s and task=%s and agent=%s and state='open'",
        (agent, room, run["task"], run["agent"]),
    )
    native = config[0]["provider"] != "external"
    request = agent_runs.Start(
        key="moved:" + str(run["id"]),
        task=run["task"],
        allow_provider=settings["allow_provider"] or allow_provider,
        tools={
            tool
            for tool in settings["tools"]
            if native and tool_catalog.approved(config[0], {tool})
        },
        publish_findings=settings["publish_findings"]
        and "knowledge.publish" in config[0]["permissions"],
        max_steps=settings["max_steps"],
        instructions=settings["instructions"],
        preference=settings["preference"],
        external=agent_runs.External.model_validate(settings.get("external") or {}),
    )
    tried = [*settings.get("tried", []), str(run["agent"])]
    moved = agent_runs.create(
        db, room, run["actor"], request, team=settings.get("team"), tried=tried
    )
    handover.give(db, room, moved["id"], packet)
    planning.event(
        db,
        room,
        run["task"],
        actor,
        "task.reassigned",
        run=str(moved["id"]),
        previous=str(run["agent"]),
        agent=str(agent),
        reason=reason,
    )
    return moved


def failover(store):
    """Move work inside its authorized team when a worker is lost, not when work is refused."""
    with store.connect() as db:
        row = db.execute(
            """select r.id,a.id from agent_runs a join rooms r on r.id=a.room
            where a.settings ? 'team' and not a.checkpoint ? 'failover'
              and not exists(select 1 from primary_missions h where h.room=a.room and h.halted)
              and ((a.state='failed' and coalesce((a.checkpoint->>'lost')::boolean,false))
                or (a.state='ready' and a.settings->>'runtime'='external'
                  and a.created<clock_timestamp()-interval '120 seconds'
                  and not exists(select 1 from gateway_workers w where w.room=a.room
                    and w.agent=a.agent and w.heartbeat>clock_timestamp()-interval '120 seconds')
                  and not exists(select 1 from work_dependencies d join work_tasks p
                    on p.room=d.room and p.key=d.requires where d.room=a.room and d.task=a.task
                    and p.status<>'completed')))
            order by a.created limit 1 for update of r skip locked"""
        ).fetchone()
        if not row:
            return False
        room, run = row[0], agent_runs.load(db, *row)
        db.execute(
            """update agent_runs set checkpoint=checkpoint||'{"failover":true}'
            where room=%s and id=%s""",
            row,
        )
        run["checkpoint"]["failover"] = True
        settings = run["settings"]
        excluded = {str(run["agent"]), *settings.get("tried", [])}
        team = {UUID(agent) for agent in settings["team"] if agent not in excluded}
        item = {**agent_runs.task(db, room, run["task"]), "assignee": None}
        choices = [
            choice
            for choice in recommendations(
                db, room, run["actor"], item, team, settings["allow_provider"]
            )
            if choice["online"]
        ]
        reason = run["checkpoint"].get("reason") or "The worker is not connected."
        for choice in choices:
            try:
                with db.transaction():
                    reassign(db, room, run, choice["agent"], reason, "system")
                return True
            except HTTPException:
                run = agent_runs.load(db, *row)
        planning.event(
            db,
            room,
            run["task"],
            "system",
            "task.reassignment_unavailable",
            reason=reason,
        )
        if run["state"] == "failed":
            teamwork.answer(db, room, run, f"No answer: {reason}", answered=False)
        return True


def progress(db, room):
    """One view of the mission for every runtime."""
    tasks = planning.task_rows(db, room)
    counts: dict[str, int] = {}
    for item in tasks:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    counted = len(tasks) - counts.get("cancelled", 0)
    current: dict[UUID, list] = {}
    for agent, rid, task, state, note in db.execute(
        """select agent,id,task,state,checkpoint->>'progress' from agent_runs where room=%s
        and state not in ('completed','failed','cancelled') order by created""",
        (room,),
    ):
        current.setdefault(agent, []).append(
            {"run": rid, "task": task, "state": state, "note": note}
        )
    completed = {item["key"] for item in tasks if item["status"] == "completed"}
    return {
        "tasks": {"total": len(tasks), **counts},
        "percent": round(100 * len(completed) / counted) if counted else 0,
        "next": [
            item["key"]
            for item in tasks
            if item["status"] == "waiting" and completed.issuperset(item["depends_on"])
        ],
        "agents": [
            {**item, "runs": current.get(item["agent"], [])}
            for item in registry(db, room)
        ],
    }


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
    def candidates(
        task: planning.TaskKey,
        authorization: str = Header(),
        goal: scheduling.Goal = "balanced",
    ):
        with access(authorization, "mission.observe") as (db, room, actor):
            protected(db, room)
            return recommendations(
                db, room, actor, agent_runs.task(db, room, task), goal=goal
            )

    @router.get("/records")
    def records(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return {
                agent: scheduling.record(runs)
                for agent, runs in scheduling.history(db, room).items()
            }

    @router.get("/capabilities")
    def capabilities(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return registry(db, room)

    @router.get("/progress")
    def mission_progress(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return progress(db, room)

    @router.post("/runs/{rid}/reassign", status_code=202)
    def move(rid: UUID, body: Reassignment, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            run = agent_runs.load(db, room, rid)
            if run["version"] != body.version:
                raise HTTPException(409, "The run changed. Refresh before updating it.")
            if run["actor"] != actor:
                raise HTTPException(
                    403, "Only the person who started this run can move it."
                )
            return reassign(
                db,
                room,
                run,
                body.agent,
                "Moved by a coordinator. " + body.note
                if body.note.strip()
                else "Moved by a coordinator.",
                actor,
                body.allow_provider,
            )

    @router.post("/team", status_code=202)
    def team(body: TeamRequest, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return enqueue_team(db, room, actor, body)

    return router
