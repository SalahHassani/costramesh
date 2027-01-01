"""What is going on now: the plan with its state, and for each agent what is recorded
about its work. A note is what an agent chose to report. Nothing is guessed, and no
hidden reasoning is shown."""

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from missions import agreements, planning
from security import grants, leaks

SCHEMA = """
create table if not exists agent_notes(
 room bigint references rooms on delete cascade, cursor bigserial, name text not null,
 task text not null default '', body text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,cursor));
"""
NOTE = 500
AN_HOUR = 30


class Note(BaseModel):
    text: str = Field(max_length=NOTE, pattern=r"\S")
    task: str = Field(default="", max_length=64)


def add_note(db, room, actor, body):
    leaks.guard(db, room, body.text)
    # The sandbox is locked by the change, so two notes cannot both be the thirtieth.
    (recent,) = db.execute(
        """select count(*) from agent_notes where room=%s and name=%s
        and created>clock_timestamp()-interval '1 hour'""",
        (room, actor),
    ).fetchone()
    if recent >= AN_HOUR:
        raise HTTPException(429, f"At most {AN_HOUR} notes in an hour.")
    (cursor,) = db.execute(
        """insert into agent_notes(room,name,task,body) values(%s,%s,%s,%s)
        returning cursor""",
        (room, actor, body.task, body.text),
    ).fetchone()
    return {"cursor": cursor}


def changed_paths(db, room, agent):
    """Paths that the newest workspace of an agent changed against its start."""
    row = db.execute(
        """select r.tree,p.tree from workspaces w
        join workspace_revisions r on r.room=w.room and r.workspace=w.id and r.number=w.head
        join project_versions p on p.room=w.room and p.project=w.project and p.version=w.base
        where w.room=%s and w.agent=%s order by w.created desc limit 1""",
        (room, agent),
    ).fetchone()
    if not row:
        return []
    head, base = row
    return sorted(
        path for path in head.keys() | base.keys() if head.get(path) != base.get(path)
    )


def view(db, room, actor):
    tasks = planning.task_rows(db, room)
    visible = {
        fid for fid, item in grants.rights(db, room, actor).items() if item["readable"]
    }
    file_names = dict(db.execute("select id,name from files where room=%s", (room,)))
    agents = db.execute(
        """select id::text,name,worker,owner,shared,paused from agents
        where room=%s order by name,id""",
        (room,),
    ).fetchall()
    # A private agent, and the key that works for it, are shown to its owner only.
    hidden = {
        worker
        for _id, _name, worker, owner, shared, _paused in agents
        if not shared and owner != actor and worker
    }
    people = [
        {"id": aid, "name": name, "actor": worker or name, "paused": paused}
        for aid, name, worker, owner, shared, paused in agents
        if shared or owner == actor
    ]
    known = {person["actor"] for person in people} | {p["name"] for p in people}
    for (name,) in db.execute(
        "select name from assignments where room=%s and not human order by name",
        (room,),
    ).fetchall():
        if name not in known and name not in hidden:
            people.append({"id": None, "name": name, "actor": name, "paused": False})
    roles = dict(
        db.execute("select agent::text,role from mission_roles where room=%s", (room,))
    )
    notes: dict = {}
    for name, task, body, created in db.execute(
        """select distinct on (name) name,task,body,created from agent_notes
        where room=%s order by name,cursor desc""",
        (room,),
    ):
        notes[name] = {"task": task, "text": body, "at": created.isoformat()}
    leases = {
        task: (holder, alive)
        for task, holder, alive in db.execute(
            """select task,actor,expires>clock_timestamp() from work_leases
            where room=%s""",
            (room,),
        )
    }
    running = {
        str(agent): (task, alive)
        for agent, task, alive in db.execute(
            """select agent,task,coalesce(deadline>clock_timestamp(),true)
            from agent_runs where room=%s and state='running'""",
            (room,),
        )
    }
    tokens = {
        str(agent): total
        for agent, total in db.execute(
            """select agent,sum(input_tokens+output_tokens) from usage_records
            where room=%s and agent is not null group by agent
            having sum(input_tokens+output_tokens)>0""",
            (room,),
        )
    }
    handed = agreements.hand_ins(db, room)
    board = {item["name"]: item for item in agreements.now(db, room)}
    titles = {task["key"]: task["title"] for task in tasks}
    shown = []
    for person in people:
        aid, who = person["id"], person["actor"]
        step, state = None, "waiting"
        for task, (holder, alive) in leases.items():
            if holder == who:
                step, state = task, "working" if alive else "quiet"
        if aid in running:
            task, alive = running[aid]
            step, state = task, "working" if alive else "quiet"
        title = titles.get(step) if step else None
        if not title:
            found = board.get(who) or board.get(person["name"])
            if found:
                title = found["task"]
                state = "quiet" if found["silent"] else "working"
        files, checks = set(), []
        for item in handed.values():
            if item["actor"] == who:
                files |= {
                    file_names[f["id"]] for f in item["files"] if f["id"] in visible
                }
                checks += item["checks"]
        tools = []
        if aid:
            files |= {
                file_names[fid]
                for (fid,) in db.execute(
                    """select distinct a.file from run_artifacts a join agent_runs r
                    on r.room=a.room and r.id=a.run where a.room=%s and r.agent=%s""",
                    (room, aid),
                )
                if fid in visible
            }
            files |= set(changed_paths(db, room, aid))
            tools = [
                f"{tool}: {result}"
                for tool, result in db.execute(
                    """select tool,state from tool_executions where room=%s and agent=%s
                    order by created desc limit 5""",
                    (room, aid),
                )
            ]
            checks += [
                {"name": profile, "result": result}
                for profile, result in db.execute(
                    """select c.profile,c.state from workspace_checks c join workspaces w
                    on w.room=c.room and w.id=c.workspace
                    where c.room=%s and w.agent=%s order by c.created desc limit 5""",
                    (room, aid),
                )
            ]
        shown.append(
            {
                "name": person["name"],
                "role": roles.get(aid)
                or next(
                    (
                        t["role"]
                        for t in tasks
                        if aid and t["assignee"] == aid and t.get("role")
                    ),
                    "",
                ),
                "state": "paused" if person["paused"] else state,
                "step": title,
                "note": notes.get(who),
                "files": sorted(files)[:20],
                "checks": checks[-8:],
                "tools": tools,
                "tokens": tokens.get(aid),
            }
        )
    names = {person["id"]: person["name"] for person in people if person["id"]}
    return {
        "plan": [
            {
                "key": task["key"],
                "title": task["title"],
                "role": task.get("role", ""),
                "state": "quiet"
                if task["status"] == "running"
                and not leases.get(task["key"], (None, True))[1]
                else task["status"],
                "who": names.get(task["assignee"]) or task.get("person") or None,
                "done": task["status"] == "completed",
                "accepted": bool(task.get("accepted")),
                "result": (task.get("result") or "")[:200],
            }
            for task in sorted(tasks, key=lambda t: (len(t["depends_on"]), t["key"]))
        ],
        "agents": shown,
    }


def routes(access, woken):
    router = APIRouter()

    @router.get("/live")
    def live(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            return view(db, room, actor)

    @router.post("/notes")
    def note(body: Note, authorization: str = Header()):
        with access(authorization, "post") as (db, room, actor):
            made = add_note(db, room, actor, body)
        woken(authorization)
        return made

    return router
