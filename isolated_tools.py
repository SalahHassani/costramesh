"""Schedule installed, import-free WebAssembly integer tools as mission work."""

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import contracts
import planning
import plugins
from coding import protected

SCHEMA = """
create table wasm_jobs(
 room bigint not null, task text not null, actor text not null, actor_digest bytea not null,
 tool text not null, tool_digest bytea not null, argument int not null,
 primary key(room,task), foreign key(room,task) references work_tasks(room,key) on delete cascade);
"""


class Operation(BaseModel):
    tool: str = Field(max_length=80, pattern=r"\S")
    argument: int = Field(ge=-(2**31), lt=2**31)


def details(db, room, task):
    return db.execute(
        """select a.name,a.powers,a.role,r.security,k.digest,j.actor_digest,
                  t.code,sha256(t.code),j.tool_digest,j.argument,k.expires>now() and r.expires>now()
        from wasm_jobs j join rooms r on r.id=j.room
        join assignments a on a.room=j.room and a.name=j.actor
        join member_keys k on k.room=a.room and k.name=a.name
        join shared_tools t on t.room=j.room and t.name=j.tool where j.room=%s and j.task=%s""",
        (room, task),
    ).fetchone()


def allowed(row, policy, room):
    return (
        row
        and row[10]
        and row[4] == row[5]
        and row[7] == row[8]
        and policy.check(row[:4], "tool.invoke", room)
    )


def dispatch(store, policy):
    with store.connect() as db:
        item = db.execute(
            """select r.id,j.task from wasm_jobs j join rooms r on r.id=j.room
            join work_tasks t on t.room=j.room and t.key=j.task
            where t.status='waiting' and not exists(
                select 1 from work_dependencies d join work_tasks p on p.room=d.room and p.key=d.requires
                where d.room=j.room and d.task=j.task and p.status<>'completed')
            order by r.id,j.task limit 1 for update of r skip locked"""
        ).fetchone()
        if not item:
            return False
        room, task = item
        row = details(db, room, task)
        if not allowed(row, policy, room):
            db.execute("delete from wasm_jobs where room=%s and task=%s", (room, task))
            db.execute(
                "update work_tasks set status='blocked',revision=revision+1 where room=%s and key=%s",
                (room, task),
            )
            planning.event(db, room, task, "system", "task.tool_unavailable")
            return True
        actor, code, argument = row[0], row[6], row[9]
        state = next(
            item for item in planning.task_rows(db, room) if item["key"] == task
        )
        lease = planning.start_work(db, room, actor, state)["lease"]
    try:
        result, status = str(plugins.execute(code, argument)), "completed"
    except HTTPException as exc:
        result, status = str(exc.detail), "failed"
    with store.connect() as db:
        if not db.execute(
            "select 1 from rooms where id=%s for update", (room,)
        ).fetchone():
            return True
        if not db.execute(
            """delete from work_leases where room=%s and task=%s and token=%s
               and expires>clock_timestamp() returning task""",
            (room, task, lease),
        ).fetchone():
            return True
        if not allowed(details(db, room, task), policy, room):
            result, status = "Tool authorization changed.", "blocked"
        db.execute(
            "update work_tasks set status=%s,result=%s,revision=revision+1 where room=%s and key=%s",
            (status, result, room, task),
        )
        db.execute("delete from wasm_jobs where room=%s and task=%s", (room, task))
        planning.event(db, room, task, actor, "task.tool_" + status, result=result)
    return True


def routes(access):
    router = APIRouter(prefix="/plan")

    @router.post("/tasks/{task}/wasm", status_code=202)
    def queue(task: planning.TaskKey, body: Operation, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            from agent_runs import ACTIVE

            if db.execute(
                "select 1 from agent_runs where room=%s and task=%s and state=any(%s)",
                (room, task, list(ACTIVE)),
            ).fetchone():
                raise HTTPException(409, "An agent run already owns this task.")
            state = db.execute(
                "select status,body from work_tasks where room=%s and key=%s",
                (room, task),
            ).fetchone()
            if not state or state[0] != "waiting":
                raise HTTPException(409, "Choose a waiting task.")
            if needed := contracts.requirements(state[1]):
                raise HTTPException(
                    409, "A tool alone cannot meet: " + ", ".join(needed)
                )
            row = db.execute(
                """select sha256(t.code),k.digest from shared_tools t join member_keys k using(room)
                where t.room=%s and t.name=%s and k.name=%s and k.expires>now()""",
                (room, body.tool, actor),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Installed tool unavailable.")
            if not db.execute(
                """insert into wasm_jobs(room,task,actor,actor_digest,tool,tool_digest,argument)
                values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing returning task""",
                (room, task, actor, row[1], body.tool, row[0], body.argument),
            ).fetchone():
                raise HTTPException(409, "A tool is already queued for this task.")
            planning.event(db, room, task, actor, "task.tool_queued", tool=body.tool)
            return {"task": task, "status": "queued"}

    return router
