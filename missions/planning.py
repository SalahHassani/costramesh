"""Primary mission revisions and transactional, dependency-aware work claims."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from agents import capabilities, execution_profiles
from agents.agent_registry import Tag
from agents.capabilities import Need
from core import events, hooks, languages
from core.work_records import ACTIVE, event, member_is_human, visible_version
from missions import contracts, stages
from missions import tasks as board_tasks
from missions.contracts import Contract
from security.access_control import protected

SCHEMA = """
create table primary_missions(
 room bigint primary key references rooms on delete cascade, revision int not null);
create table primary_mission_versions(
 room bigint not null references primary_missions on delete cascade, revision int not null,
 actor text not null, content jsonb not null, created timestamptz not null default now(),
 primary key(room,revision));
create table work_tasks(
 room bigint not null references primary_missions on delete cascade, key text not null,
 owner text not null, body jsonb not null, revision int not null default 1,
 status text not null default 'waiting'
   check(status in ('waiting','running','completed','failed','cancelled','blocked')),
 result text, attempts int not null default 0,
 primary key(room,key), foreign key(room,owner) references assignments(room,name));
create table work_dependencies(
 room bigint not null, task text not null, requires text not null,
 primary key(room,task,requires),
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,requires) references work_tasks(room,key) on delete cascade);
create table work_leases(
 room bigint not null, task text not null, token uuid not null,
 actor text not null, expires timestamptz not null, attempt int not null,
 primary key(room,task), foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,actor) references assignments(room,name));
create table work_events(
 room bigint not null references primary_missions on delete cascade, cursor bigserial,
 task text, actor text not null, kind text not null, payload jsonb not null,
 created timestamptz not null default clock_timestamp(), primary key(room,cursor));
"""
TaskKey = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]


class Mission(BaseModel):
    revision: int = Field(ge=0)
    objective: str = Field(max_length=8000, pattern=r"\S")
    mode: Literal["manual", "hybrid", "automatic"] = "manual"
    constraints: str = Field(default="", max_length=4000)
    source_language: languages.Tag | None = None
    working_language: languages.Tag | None = None
    output_language: languages.Tag | None = None
    affected: list[TaskKey] = Field(default_factory=list, max_length=100)


class FileCheck(BaseModel):
    file: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)
    profile: execution_profiles.ProfileName


class Task(BaseModel):
    key: TaskKey
    revision: int = Field(default=0, ge=0)
    title: str = Field(max_length=200, pattern=r"\S")
    instructions: str = Field(max_length=6000, pattern=r"\S")
    criteria: str = Field(max_length=2000, pattern=r"\S")
    depends_on: list[TaskKey] = Field(default_factory=list, max_length=25)
    capabilities: list[Tag] = Field(default_factory=list, max_length=24)
    technologies: list[Tag] = Field(default_factory=list, max_length=16)
    source_language: languages.Tag | None = None
    working_language: languages.Tag | None = None
    output_language: languages.Tag | None = None
    assignee: UUID | None = None
    priority: int = Field(default=0, ge=-10, le=10)
    retry_limit: int = Field(default=0, ge=0, le=3)
    file_checks: list[FileCheck] = Field(default_factory=list, max_length=8)
    runtimes: list[Tag] = Field(default_factory=list, max_length=8)
    requires: list[Need] = Field(default_factory=list, max_length=12)
    reviews: int = Field(default=0, ge=0, le=3)
    contract: Contract | None = None
    inputs: Literal["accepted", "provisional"] = "accepted"
    # What part of the team's work this is. The server gives a task with a role to an
    # agent, or a person holds it. "auto" marks a choice of the server, which it may redo.
    role: str = Field(default="", max_length=40)
    person: str = Field(default="", max_length=32)
    auto: bool = False


# Finished is what an agent says. Accepted is what somebody else decided.
ACCEPTED = """
alter table work_tasks add column accepted text;
update work_tasks set accepted='system' where status='completed';
create function reopen_task() returns trigger language plpgsql as $$ begin
 new.accepted=null; return new; end $$;
create trigger reopen_task before update on work_tasks for each row
 when (new.status<>'completed' and new.accepted is not null) execute function reopen_task();
"""


# One rule for whether a task may start. By default it needs accepted inputs. A task marked
# provisional starts on finished ones, and cannot be accepted until they are accepted too.
# Tasks that already exist keep the earlier behaviour.
INPUTS = """
update work_tasks set body=body||'{"inputs":"provisional"}';
create function inputs_accepted(r bigint, k text) returns boolean language sql stable as $$
 select not exists(select 1 from work_dependencies d join work_tasks p
   on p.room=d.room and p.key=d.requires
   where d.room=r and d.task=k and (p.status<>'completed' or p.accepted is null)) $$;
create function inputs_ready(r bigint, k text) returns boolean language sql stable as $$
 select inputs_accepted(r,k) or (not exists(select 1 from work_dependencies d
     join work_tasks p on p.room=d.room and p.key=d.requires
     where d.room=r and d.task=k and p.status<>'completed')
   and exists(select 1 from work_tasks t where t.room=r and t.key=k
     and t.body->>'inputs'='provisional')) $$;
-- When an input stops being accepted, so does everything built on it, level by level.
create function unaccept_dependents() returns trigger language plpgsql as $$ begin
 update work_tasks t set accepted=null from work_dependencies d
   where d.room=new.room and d.requires=new.key and t.room=d.room and t.key=d.task
     and t.accepted is not null;
 return null; end $$;
create trigger unaccept_dependents after update of status,accepted on work_tasks for each row
 when (old.accepted is not null and new.accepted is null)
 execute function unaccept_dependents();
"""
STALE = "An input of this task is not accepted. Accept the inputs first."


def require_inputs(db, room, key):
    if not db.execute("select inputs_accepted(%s,%s)", (room, key)).fetchone()[0]:
        raise HTTPException(409, STALE)


class Accept(BaseModel):
    revision: int = Field(ge=1)
    note: str = Field(default="", max_length=2000)


class WorkResult(BaseModel):
    lease: UUID
    outcome: Literal["completed", "failed", "blocked"]
    result: str = Field(max_length=12000, pattern=r"\S")


def mission(db, room):
    row = db.execute(
        """select m.revision,v.content from primary_missions m
        join primary_mission_versions v using(room,revision) where m.room=%s""",
        (room,),
    ).fetchone()
    return {**row[1], "revision": row[0]} if row else None


def task_rows(db, room):
    return [
        {
            "key": key,
            **body,
            "owner": owner,
            "revision": rev,
            "status": state,
            "result": result,
            "attempts": attempts,
            "accepted": accepted,
            "dependencies_satisfied": ready,
            "stage": stages.of_mission(state, run, accepted, ready),
        }
        for key, body, owner, rev, state, result, attempts, accepted, ready, run in db.execute(
            """select t.key,t.body,t.owner,t.revision,t.status,t.result,t.attempts,t.accepted,
              inputs_ready(t.room,t.key),
              (select case when (r.state='waiting_for_tool'
                  and r.checkpoint->>'tool_review'='true'
                  and coalesce(r.checkpoint->>'tool_approved','false')<>'true')
                  or (r.state='paused' and r.checkpoint->>'cost_review'='true')
                then 'waiting_for_human' else r.state end
                from agent_runs r where r.room=t.room and r.task=t.key
                order by r.created desc,r.id limit 1)
            from work_tasks t where t.room=%s order by (t.body->>'priority')::int desc,t.key""",
            (room,),
        )
    ]


def save_mission(db, room, actor, body, goal_files=None):
    current = mission(db, room)
    if (current["revision"] if current else 0) != body.revision:
        raise HTTPException(409, "Reload the current objective.")
    tasks = task_rows(db, room)
    requested = set(body.affected)
    if requested - {item["key"] for item in tasks}:
        raise HTTPException(422, "An affected task does not exist.")
    # Invalidate downstream work whenever an input task is re-opened.
    affected = requested.copy()
    while True:
        downstream = {
            item["key"] for item in tasks if affected.intersection(item["depends_on"])
        }
        if downstream <= affected:
            break
        affected.update(downstream)
    revision = body.revision + 1
    content = body.model_dump(exclude={"revision", "affected"})
    # The files that were given with the goal stay with it through later changes.
    if goal_files := goal_files or (current or {}).get("goal_files"):
        content["goal_files"] = goal_files
    db.execute(
        """insert into primary_missions(room,revision) values(%s,%s)
        on conflict(room) do update set revision=excluded.revision""",
        (room, revision),
    )
    db.execute(
        "insert into primary_mission_versions(room,revision,actor,content) values(%s,%s,%s,%s)",
        (room, revision, actor, Jsonb(content)),
    )

    for key in sorted(affected):
        hooks.call(
            "mission_reopened",
            db,
            room,
            key,
            "The mission revision reopened this task.",
        )
        db.execute("delete from work_leases where room=%s and task=%s", (room, key))
        db.execute(
            """update work_tasks set status='waiting',attempts=0,result=null,revision=revision+1
            where room=%s and key=%s and status<>'cancelled'""",
            (room, key),
        )
        db.execute("delete from wasm_jobs where room=%s and task=%s", (room, key))
        db.execute(
            "update work_questions set superseded=true where room=%s and task=%s and answer is null",
            (room, key),
        )
        event(db, room, key, actor, "task.invalidated", mission_revision=revision)
    event(
        db,
        room,
        None,
        actor,
        "mission.revised",
        revision=revision,
        affected=sorted(affected),
    )
    return {**content, "revision": revision, "affected": sorted(affected)}


def check_dependencies(db, room, key, dependencies):
    existing = {
        row[0]
        for row in db.execute("select key from work_tasks where room=%s", (room,))
    }
    if set(dependencies) - existing or key in dependencies:
        raise HTTPException(
            422, "Choose existing dependencies and exclude the task itself."
        )
    graph: dict[str, list[str]] = {}
    for task, dependency in db.execute(
        "select task,requires from work_dependencies where room=%s and task<>%s",
        (room, key),
    ):
        graph.setdefault(task, []).append(dependency)
    todo, visited = list(dependencies), set()
    while todo:
        current = todo.pop()
        if current == key:
            raise HTTPException(422, "The dependency would create a cycle.")
        if current not in visited:
            todo.extend(graph.get(current, []))
            visited.add(current)


def save_task(db, room, actor, body):
    if db.execute(
        "select 1 from agent_runs where room=%s and task=%s and state=any(%s)",
        (room, body.key, list(ACTIVE)),
    ).fetchone():
        raise HTTPException(409, "Stop the active agent run before editing the task.")
    if not mission(db, room):
        raise HTTPException(409, "Set the sandbox objective before adding tasks.")
    row = db.execute(
        "select revision,status from work_tasks where room=%s and key=%s",
        (room, body.key),
    ).fetchone()
    if (row and (row[0] != body.revision or row[1] not in ("waiting", "blocked"))) or (
        not row and body.revision
    ):
        raise HTTPException(409, "This task changed or cannot be edited.")
    if (
        not row
        and db.execute(
            "select count(*) from work_tasks where room=%s", (room,)
        ).fetchone()[0]
        >= 200
    ):
        raise HTTPException(409, "Task limit reached.")
    check_dependencies(db, room, body.key, body.depends_on)
    if (
        body.assignee
        and not db.execute(
            """select 1 from agents where room=%s and id=%s and shared
          and config->'permissions' ? 'task.execute'""",
            (room, body.assignee),
        ).fetchone()
    ):
        raise HTTPException(422, "Choose a shared agent allowed to execute tasks.")
    capabilities.check_known(need.model_dump() for need in body.requires)
    for check in body.file_checks:
        if not visible_version(db, room, check.file, check.version):
            raise HTTPException(
                422, "A required check references an unavailable shared file."
            )
    db.execute(
        "update primary_missions set accepted_revision=null where room=%s", (room,)
    )
    spec = body.model_dump(mode="json", exclude={"key", "revision"})
    revision = db.execute(
        """insert into work_tasks(room,key,owner,body) values(%s,%s,%s,%s)
           on conflict(room,key) do update set body=excluded.body,
             revision=work_tasks.revision+1,status='waiting' returning revision""",
        (room, body.key, actor, Jsonb(spec)),
    ).fetchone()[0]
    if row:
        db.execute(
            "update work_questions set superseded=true where room=%s and task=%s and answer is null",
            (room, body.key),
        )
        db.execute("delete from wasm_jobs where room=%s and task=%s", (room, body.key))
    db.execute(
        "delete from work_dependencies where room=%s and task=%s", (room, body.key)
    )
    db.execute(
        """insert into work_dependencies(room,task,requires)
        select %s,%s,unnest(%s::text[])""",
        (room, body.key, sorted(set(body.depends_on))),
    )
    event(
        db,
        room,
        body.key,
        actor,
        "task.edited" if row else "task.created",
        revision=revision,
    )
    return {"key": body.key, "revision": revision}


def expire_leases(db, room):
    for task, attempt, actor in db.execute(
        """delete from work_leases l where l.room=%s and l.expires<=clock_timestamp()
        and not exists(select 1 from agent_runs r where r.room=l.room and r.work_token=l.token)
        returning task,attempt,actor""",
        (room,),
    ).fetchall():
        state = db.execute(
            """update work_tasks set revision=revision+1,status=case
                when attempts<=(body->>'retry_limit')::int then 'waiting' else 'failed' end
                where room=%s and key=%s returning status""",
            (room, task),
        ).fetchone()[0]
        if state == "failed":
            db.execute("delete from wasm_jobs where room=%s and task=%s", (room, task))
        event(
            db, room, task, "system", "task.interrupted", attempt=attempt, status=state
        )
        # The agent that went silent keeps nothing that has not started.
        hooks.call("team_changed", db, room, lost=actor)


def worker_profile(db, room, actor):
    return db.execute(
        """select id,config from agents where room=%s and worker=%s and shared
        and config->'permissions' ? 'task.execute'""",
        (room, actor),
    ).fetchone()


def eligible(db, room, actor):
    work = task_rows(db, room)
    primary = mission(db, room) or {}
    for item in work:
        for field in ("source_language", "working_language", "output_language"):
            item[field] = item.get(field) or primary.get(field)
    queued = {
        task
        for (task,) in db.execute("select task from wasm_jobs where room=%s", (room,))
    }
    queued.update(
        task
        for (task,) in db.execute(
            "select task from agent_runs where room=%s and state=any(%s)",
            (room, list(ACTIVE)),
        )
    )
    human = member_is_human(db, room, actor)
    profile = worker_profile(db, room, actor)
    if not human and not profile:
        raise HTTPException(403, "The worker lacks permission to claim mission tasks.")
    return [
        item
        for item in work
        if item["status"] == "waiting"
        and item["dependencies_satisfied"]
        and item["key"] not in queued
        and (
            human
            and not item["assignee"]
            and item.get("person") in (None, "", actor)
            or profile
            and not item.get("person")
            and item["assignee"] in (None, str(profile[0]))
            and languages.technologies(
                profile[1]["capabilities"],
                [*item["capabilities"], *item.get("technologies", [])],
            )
            and languages.supports(
                profile[1]["languages"],
                [
                    item[field]
                    for field in (
                        "source_language",
                        "working_language",
                        "output_language",
                    )
                ],
            )
            and not capabilities.unmet(db, room, profile[0], item.get("requires"))
        )
    ]


def by_hand(db, room, actor, key, outcome):
    """Requirements that nobody checks when work is finished without an agent run."""
    row = db.execute(
        "select body from work_tasks where room=%s and key=%s", (room, key)
    ).fetchone()
    unproven = contracts.requirements(row[0]) if row and outcome == "completed" else []
    if unproven and (
        "a second person" in unproven or not member_is_human(db, room, actor)
    ):
        raise HTTPException(
            409,
            "This task has requirements that only an accepted agent run can meet: "
            + ", ".join(unproven),
        )
    return unproven


def start_work(db, room, actor, task):
    key = task["key"]
    token = uuid4()
    attempt = db.execute(
        """update work_tasks set status='running',attempts=attempts+1,revision=revision+1
        where room=%s and key=%s returning attempts""",
        (room, key),
    ).fetchone()[0]
    expires = db.execute(
        """insert into work_leases(room,task,token,actor,expires,attempt)
        values(%s,%s,%s,%s,clock_timestamp()+interval '60 seconds',%s) returning expires""",
        (room, key, token, actor, attempt),
    ).fetchone()[0]
    event(db, room, key, actor, "task.started", attempt=attempt)
    return {
        **task,
        "status": "running",
        "revision": task["revision"] + 1,
        "attempts": attempt,
        "lease": token,
        "expires": expires,
    }


def routes(access):
    router = APIRouter(prefix="/plan")

    @router.get("/mission")
    def current(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return mission(db, room)

    @router.put("/mission")
    def update(body: Mission, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return save_mission(db, room, actor, body)

    @router.get("/tasks")
    def tasks(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return task_rows(db, room)

    @router.put("/tasks")
    def put_task(
        body: Task,
        authorization: str = Header(),
        from_board: str = Query(default="", max_length=64),
        from_revision: int = Query(default=0, ge=0),
    ):
        """Add or change a task. With from_board, a task of the chat board moves here."""
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            if from_board and body.revision:
                raise HTTPException(422, "A moved task is a new mission task.")
            saved = save_task(db, room, actor, body)
            if from_board:
                # In the same transaction, so the work is never in both or in neither.
                board_tasks.retire(db, room, actor, from_board, from_revision, body.key)
            return saved

    @router.post("/claim")
    def claim(authorization: str = Header(), key: TaskKey | None = None):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            expire_leases(db, room)
            current = db.execute(
                """select 1 from work_leases l where l.room=%s and l.actor=%s and not exists(
                    select 1 from agent_runs r where r.room=l.room and r.work_token=l.token)""",
                (room, actor),
            ).fetchone()
            if current:
                raise HTTPException(409, "Complete or release the active task first.")
            for task in eligible(db, room, actor):
                if key is None or task["key"] == key:
                    return start_work(db, room, actor, task)
            return None

    @router.post("/tasks/{key}/heartbeat")
    def heartbeat(key: TaskKey, lease: UUID, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            if not member_is_human(db, room, actor) and not worker_profile(
                db, room, actor
            ):
                raise HTTPException(403)
            row = db.execute(
                """update work_leases set expires=clock_timestamp()+interval '60 seconds'
                where room=%s and task=%s and actor=%s and token=%s and expires>clock_timestamp()
                returning expires""",
                (room, key, actor, lease),
            ).fetchone()
            if not row:
                raise HTTPException(409, "This task lease is no longer active.")
            return {"expires": row[0]}

    @router.post("/tasks/{key}/result")
    def result(key: TaskKey, body: WorkResult, authorization: str = Header()):
        with access(authorization, "studio.write") as (db, room, actor):
            protected(db, room)
            if not member_is_human(db, room, actor) and not worker_profile(
                db, room, actor
            ):
                raise HTTPException(403)
            unproven = by_hand(db, room, actor, key, body.outcome)
            row = db.execute(
                """delete from work_leases where room=%s and task=%s and actor=%s and token=%s
                and expires>clock_timestamp() returning attempt""",
                (room, key, actor, body.lease),
            ).fetchone()
            if not row:
                raise HTTPException(409, "This task lease is no longer active.")
            state = db.execute(
                """update work_tasks set result=%s,accepted=%s,revision=revision+1,status=case
                when %s='failed' and attempts<=(body->>'retry_limit')::int then 'waiting'
                else %s end where room=%s and key=%s returning status""",
                (
                    body.result,
                    actor
                    if member_is_human(db, room, actor)
                    and db.execute(
                        "select inputs_accepted(%s,%s)", (room, key)
                    ).fetchone()[0]
                    else None,
                    body.outcome,
                    body.outcome,
                    room,
                    key,
                ),
            ).fetchone()[0]
            event(
                db,
                room,
                key,
                actor,
                "task." + body.outcome,
                attempt=row[0],
                status=state,
                result=body.result,
                **({"unproven": unproven} if unproven else {}),
            )
            return {"status": state}

    @router.post("/tasks/{key}/accept")
    def accept(key: str, body: Accept, authorization: str = Header()):
        """A person takes over the result of a worker that finished without a review."""
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            require_inputs(db, room, key)
            if not db.execute(
                """update work_tasks set accepted=%s where room=%s and key=%s and revision=%s
                and status='completed' and accepted is null returning key""",
                (actor, room, key, body.revision),
            ).fetchone():
                raise HTTPException(409, "This task has no result that waits for you.")
            event(db, room, key, actor, "task.accepted", note=body.note)
            return {"accepted": actor}

    @router.get("/events")
    def history(
        authorization: str = Header(), after: int = Query(default=0, ge=0, lt=2**63)
    ):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return events.after(db, room, after)

    return router
