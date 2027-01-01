"""What happened during a task, put together from what the server recorded itself.

Nothing is stored twice. The records are append-only or kept as deliverables, so the same
question gets the same answer later. An agent's own summary is shown as its claim and
never decides what happened.
"""

import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query

from agents import agent_runs
from core import events
from core.redaction import redact
from core.work_records import people_only
from missions import evaluation, planning
from security import audit_chain, grants
from security.access_control import protected

SCHEMA_NAME = "costramesh.task-footprint"
VERSION = 1
MOST = 1000
SHOWN = 2000
# What a person looks for, and the kinds of events that belong to it. Some belong to two.
GROUPS = {
    "progress": r"^(task\.(created|edited|scheduled|started|completed|failed|blocked|cancelled)"
    r"|agent\.run\.|mission\.)",
    "context": r"^(agent\.context|memory|agent\.memory|agent\.knowledge)\.",
    "tools": r"^(agent\.tool|tools?)\.|^task\.tool_",
    "decisions": r"^agent\.tool\.(review_requested|approved|rejected)$|^plan\."
    r"|^agent\.run\.(decision|control_requested|waiting_for_human)$"
    r"|^agent\.delegation\.(accepted|rejected)$|\.waived$|^agent\.review\.resolved$"
    r"|^workspace\.(approve|reject)$|^mission\.completed$|^memory\.decided$|^usage\.\w+_changed$",
    "files": r"^agent\.artifact\.|^workspace\.(opened|changed|approve|reject)",
    "tests": r"^(workspace|artifact)\.check\.",
    "teamwork": r"^agent\.(delegation|question|message|review)\.|^task\.(question|answered|reassigned)$",
    "workers": r"^agent\.(worker|credential|paused|resumed|run\.recovery)",
    "problems": r"(failed|interrupted|refused|disconnected|recovery|unavailable|missing"
    r"|indeterminate|cancelled|rejected|waiting|halted|exceeded|reached)$",
}


def names(db, room, reader=None):
    """Agents by id. For one reader, without private agents of others that never worked."""
    return {
        str(aid): name
        for aid, name in db.execute(
            """select id,name from agents a where room=%(room)s
            and (%(reader)s::text is null or shared or owner=%(reader)s or exists(
              select 1 from agent_runs r where r.room=a.room and r.agent=a.id))""",
            {"room": room, "reader": reader},
        ).fetchall()
    }


def groups_of(kind):
    return [name for name, pattern in GROUPS.items() if re.search(pattern, kind)]


def entries(db, room, *, task="", agent="", tool="", group="", before=0, most=100):
    """Events that fit, newest first, with the link that makes a change visible."""
    sandbox = db.execute("select invite from rooms where id=%s", (room,)).fetchone()[0]
    found = db.execute(
        f"""select {events.COLUMNS},hash from work_events where room=%(room)s
         and (%(before)s=0 or cursor<%(before)s)
         and (%(task)s='' or task=%(task)s or (task is null and exists(
           select 1 from jsonb_array_elements_text(case when jsonb_typeof(payload->'runs')='array'
             then payload->'runs' else '[]' end) held join agent_runs r
           on r.room=%(room)s and r.id::text=held and r.task=%(task)s)))
         and (%(agent)s='' or payload->>'agent'=%(agent)s
           or 'agent:'||%(agent)s in (actor,source)
           or payload->>'run' in (select id::text from agent_runs
             where room=%(room)s and agent::text=%(agent)s))
         and (%(tool)s='' or payload->>'tool'=%(tool)s)
         and (%(kinds)s='' or kind ~ %(kinds)s)
        order by cursor desc limit %(most)s""",
        {
            "room": room,
            "task": task,
            "agent": agent,
            "tool": tool,
            "kinds": GROUPS.get(group, ""),
            "before": before,
            "most": most,
        },
    ).fetchall()
    return [
        {
            **events.envelope(sandbox, row[:-1]),
            "groups": groups_of(row[7]),
            "hash": row[-1],
        }
        for row in found
    ]


def short(value):
    """A value for reading, without what looks like a credential, or only its size."""
    text = str(value)
    return redact(value) if len(text) <= SHOWN else {"left_out": len(text)}


def receipts(db, room, task):
    """One receipt for each call of a tool that the server ran or refused to run."""
    columns = """id run step task agent tool version input input_digest side_effect state
        approver output error attempts created started finished"""
    result = []
    for row in db.execute(
        f"""select {",".join(columns.split())} from tool_executions
        where room=%s and task=%s order by created,id""",
        (room, task),
    ):
        item = dict(zip(columns.split(), row, strict=True))
        started, finished = item["started"], item["finished"]
        output = item["output"]
        waited = item["side_effect"] and item["state"] == "awaiting_approval"
        result.append(
            {
                "call": item["id"],
                "run": item["run"],
                "task": item["task"],
                "agent": item["agent"],
                "tool": item["tool"],
                "version": item["version"],
                "input": short(item["input"]),
                "input_sha256": item["input_digest"],
                "output": {
                    "characters": len(str(output)) if output is not None else 0,
                    "url": f"/tools/executions?run={item['run']}",
                },
                "files": [output["id"]]
                if isinstance(output, dict) and "id" in output
                else [],
                "permission": {
                    "needed": "a person" if item["side_effect"] else "a grant",
                    "decision": "waiting"
                    if waited
                    else "rejected"
                    if item["state"] == "rejected"
                    else "granted",
                    # A tool that changes something can also have a standing approval.
                    "by": item["approver"] or ("" if waited else "standing grant"),
                },
                "requested": item["created"],
                "started": started,
                "finished": finished,
                "seconds": round((finished - started).total_seconds(), 3)
                if started and finished
                else None,
                "state": item["state"],
                "error": redact(item["error"] or "") or None,
                "attempts": item["attempts"],
            }
        )
    return result


def origin(db, room, key):
    """The task that this one came from, and how."""
    for how, query in (
        (
            "delegated",
            """select d.task from delegated_tasks t join agent_delegations d
            on d.room=t.room and d.id=t.delegation where t.room=%s and t.task=%s""",
        ),
        (
            "review",
            """select r.task from agent_reviews v join agent_runs r
            on r.room=v.room and r.id=v.subject_run where v.room=%s and v.task=%s""",
        ),
        (
            "question",
            """select r.task from agent_questions q join agent_runs r
            on r.room=q.room and r.id=q.run where q.room=%s and q.task=%s""",
        ),
    ):
        if row := db.execute(query, (room, key)).fetchone():
            return {"task": row[0], "how": how}
    return None


def decision(db, room, rid):
    """Which person accepted the result of a run, and when."""
    row = db.execute(
        """select actor,created from work_events where room=%s and kind='agent.run.decision'
        and payload->>'run'=%s and payload->>'action'='accept' order by cursor desc limit 1""",
        (room, str(rid)),
    ).fetchone()
    return {"by": row[0], "at": row[1]} if row else None


def mission_at(db, room, moment):
    row = db.execute(
        """select max(revision) from primary_mission_versions
        where room=%s and created<=%s""",
        (room, moment),
    ).fetchone()
    return row[0]


def file_history(db, room, fid, reader=""):
    """Every version of a file: who made it, for what, how it was checked and accepted.

    The digest of a short text gives the text away, so it needs the right to read."""
    versions = db.execute(
        """select f.name,v.version,v.author,v.created,octet_length(v.content),
          encode(sha256(v.content),'hex') from files f join versions v using(room,id)
        where f.room=%s and f.id=%s order by v.version""",
        (room, fid),
    ).fetchall()
    if not versions:
        raise HTTPException(404, "File unavailable.")
    readable = grants.rights(db, room, reader)[fid]["readable"]
    made = {
        version: (run, attempt)
        for version, run, attempt in db.execute(
            """select version,run::text,attempt from run_artifacts where room=%(room)s and file=%(file)s
            union all select (payload->>'version')::int,payload->>'run',null from work_events
            where room=%(room)s and kind='agent.tool.completed' and payload->>'file'=%(file)s""",
            {"room": room, "file": fid},
        ).fetchall()
    }
    result: list[dict[str, Any]] = []
    for name, version, author, created, size, sha in versions:
        run, attempt = made.get(version, (None, None))
        task = db.execute(
            "select task,agent,state from agent_runs where room=%s and id=%s",
            (room, run),
        ).fetchone()
        result.append(
            {
                "file": fid,
                "name": name,
                "version": version,
                "sha256": sha if readable else None,
                "bytes": size,
                "author": author,
                "created": created,
                "previous": result[-1]["version"] if result else None,
                "mission": mission_at(db, room, created),
                "task": task[0] if task else None,
                "run": run,
                "attempt": attempt,
                "tests": [
                    dict(zip(("check", "task", "profile", "state", "ran"), row))
                    for row in db.execute(
                        """select id,task,profile,state,created from artifact_checks
                        where room=%s and file=%s and version=%s order by created""",
                        (room, fid, version),
                    )
                ],
                "reviews": evaluation.reviews(db, room, run) if run else [],
                "accepted": decision(db, room, run) if run else None,
                "used_by": [
                    row[0]
                    for row in db.execute(
                        """select distinct task from work_events where room=%s
                        and kind='agent.tool.completed' and payload->'read'->>'name'=%s
                        and payload->'read'->>'version'=%s and task is not null order by 1""",
                        (room, name, str(version)),
                    )
                ],
            }
        )
    return result


def code_history(db, room, project, path):
    """Every approved version of a project in which this path changed."""
    result: list[dict[str, Any]] = []
    before = None
    for version, sha, digest, actor, note, created, wid in db.execute(
        """select version,tree->>%s,digest,actor,note,created,workspace
        from project_versions where room=%s and project=%s order by version""",
        (path, room, project),
    ).fetchall():
        if sha == before:
            continue
        desk = db.execute(
            "select task,agent,base from workspaces where room=%s and id=%s",
            (room, wid),
        ).fetchone()
        result.append(
            {
                "project": project,
                "path": path,
                "version": version,
                "sha256": sha,
                "removed": sha is None,
                "previous": result[-1]["version"] if result else None,
                "base": desk[2] if desk else None,
                "created": created,
                "mission": mission_at(db, room, created),
                "task": desk[0] if desk else None,
                "author": f"agent:{desk[1]}" if desk else actor,
                "workspace": wid,
                "tests": [
                    dict(zip(("check", "profile", "state", "ran"), row))
                    for row in db.execute(
                        """select id,profile,state,created from workspace_checks
                        where room=%s and workspace=%s and digest=%s order by created""",
                        (room, wid, digest),
                    )
                ],
                "accepted": {"by": actor, "at": created, "note": note},
            }
        )
        before = sha
    if not result:
        raise HTTPException(404, "No version of this project has that file.")
    return result


def produced(db, room, task):
    """The files and code that came out of a task, with their history."""
    ids = [
        row[0]
        for row in db.execute(
            """select a.file from run_artifacts a join agent_runs r on r.room=a.room and r.id=a.run
            where a.room=%(room)s and r.task=%(task)s
            union select payload->>'file' from work_events where room=%(room)s
             and task=%(task)s and kind='agent.tool.completed' and payload ? 'file' order by 1""",
            {"room": room, "task": task},
        ).fetchall()
    ]
    files = [
        item
        for fid in ids
        for item in file_history(db, room, fid)
        if item["task"] == task
    ]
    code = [
        {
            "workspace": row[0],
            "project": row[1],
            "revision": row[2],
            "parent": row[2] - 1 if row[2] else None,
            "base": row[3],
            "digest": row[4],
            "author": row[5],
            "created": row[6],
            "state": row[7],
        }
        for row in db.execute(
            """select w.id,w.project,r.number,w.base,r.digest,r.author,r.created,w.state
            from workspaces w join workspace_revisions r on r.room=w.room and r.workspace=w.id
            where w.room=%s and w.task=%s order by w.created,r.number""",
            (room, task),
        )
    ]
    return {"files": files, "code": code}


def footprint(db, room, key):
    task = agent_runs.task(db, room, key)
    runs = [
        evaluation.report(db, room, rid)
        for (rid,) in db.execute(
            "select id from agent_runs where room=%s and task=%s order by created,id",
            (room, key),
        ).fetchall()
    ]
    found = entries(db, room, task=key, most=MOST + 1)
    history = found[:MOST][::-1]
    kinds = [item["kind"] for item in history]
    ends = [run["completed"] for run in runs]
    starts = [run["started"] for run in runs if run["started"]]
    mission = planning.mission(db, room)
    return {
        "schema": SCHEMA_NAME,
        "version": VERSION,
        "task": {
            "key": key,
            "title": task["title"],
            "criteria": task["criteria"],
            "state": task["status"],
            "revision": task["revision"],
            "depends_on": task["depends_on"],
            "origin": origin(db, room, key),
        },
        "sandbox": db.execute(
            "select invite from rooms where id=%s", (room,)
        ).fetchone()[0],
        "mission": {"revision": mission["revision"], "objective": mission["objective"]},
        "started": min(starts, default=None),
        "ended": max(ends) if runs and all(ends) else None,
        "retries": kinds.count("agent.run.recovery") + max(len(runs) - 1, 0),
        "cancellations": kinds.count("agent.run.cancelled"),
        "outcome": runs[-1]["outcome"] if runs else "not started",
        "accepted_by": next(
            (run["decision"]["by"] for run in reversed(runs) if run["decision"]["by"]),
            None,
        ),
        "runs": runs,
        "tools": receipts(db, room, key),
        "deliverables": produced(db, room, key),
        "events": history,
        "events_left_out": len(found) > MOST,
    }


def timeline(db, room):
    """Tasks as lines, runs and attempts as bars, and the moments that matter on them."""
    known = names(db, room)
    lines: dict[str, dict[str, Any]] = {
        item["key"]: {
            "key": item["key"],
            "title": item["title"],
            "state": item["status"],
            "depends_on": item["depends_on"],
            "origin": origin(db, room, item["key"]),
            "runs": [],
            "moments": [],
        }
        for item in planning.task_rows(db, room)
    }
    bars: dict[UUID, dict[str, Any]] = {}
    for rid, task, agent, state, number, how, started, ended in db.execute(
        """select r.id,r.task,r.agent,r.state,s.step,s.state,s.started,case when s.state<>'running'
           then s.started+coalesce((s.receipt->>'elapsed_ms')::float,
             (s.receipt->>'latency_ms')::float,0)*interval '1 millisecond' end
        from agent_runs r left join agent_run_steps s on s.room=r.room and s.run=r.id
        where r.room=%s order by r.created,r.id,s.step""",
        (room,),
    ):
        if rid not in bars:
            bars[rid] = {
                "run": rid,
                "agent": agent,
                "name": known.get(str(agent), "Removed agent"),
                "state": state,
                "attempts": [],
            }
            lines[task]["runs"].append(bars[rid])
        if number is not None:
            bars[rid]["attempts"].append(
                {"attempt": number, "state": how, "started": started, "ended": ended}
            )
    pattern = "|".join(
        f"({GROUPS[name]})"
        for name in ("problems", "decisions", "files", "tests", "teamwork")
    )
    marks = db.execute(
        """select cursor,task,kind,created from work_events where room=%s and task is not null
        and kind ~ %s order by cursor desc limit %s""",
        (room, pattern, MOST),
    ).fetchall()
    for cursor, task, kind, created in reversed(marks):
        if task in lines:
            lines[task]["moments"].append(
                {
                    "cursor": cursor,
                    "kind": kind,
                    "groups": groups_of(kind),
                    "at": created,
                }
            )
    starts, now = db.execute(
        "select min(created),clock_timestamp() from work_events where room=%s", (room,)
    ).fetchone()
    return {"from": starts, "until": now, "tasks": list(lines.values())}


def routes(access):
    router = APIRouter(prefix="/audit")

    def reader(db, room, actor):
        protected(db, room)
        people_only(db, room, actor)

    @router.get("/timeline")
    def overview(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            return timeline(db, room)

    @router.get("/events")
    def search(
        authorization: str = Header(),
        task: str = Query(default="", max_length=64),
        agent: str = Query(default="", max_length=64),
        tool: str = Query(default="", max_length=200),
        group: str = Query(default="", max_length=20),
        before: int = Query(default=0, ge=0, lt=2**63),
        limit: int = Query(default=100, ge=1, le=200),
    ):
        """Events that fit all filters, newest first."""
        if group and group not in GROUPS:
            raise HTTPException(422, "Choose one of: " + ", ".join(GROUPS))
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            found = entries(
                db,
                room,
                task=task,
                agent=agent,
                tool=tool,
                group=group,
                before=before,
                most=limit + 1,
            )
            tools = [
                row[0]
                for row in db.execute(
                    """select distinct payload->>'tool' from work_events
                    where room=%s and payload ? 'tool' order by 1 limit 200""",
                    (room,),
                )
            ]
            return {
                "events": found[:limit],
                "more": len(found) > limit,
                "agents": names(db, room, actor),
                "tools": [name for name in tools if name],
                "groups": list(GROUPS),
            }

    @router.get("/tasks/{task}")
    def one(task: str, authorization: str = Header()):
        """The complete record of a task, also as an export."""
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            return footprint(db, room, task)

    @router.get("/report")
    def report(authorization: str = Header()):
        """The records of all tasks, and whether anything was changed afterwards."""
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            line = timeline(db, room)
            return {
                "schema": "costramesh.mission-footprint",
                "version": VERSION,
                "agents": names(db, room, actor),
                "integrity": audit_chain.verify(db, room),
                "timeline": line,
                "tasks": [footprint(db, room, item["key"]) for item in line["tasks"]],
            }

    @router.get("/files/{file}")
    def origin_of(file: str, authorization: str = Header()):
        """Who made each version of a file, for which task, and who accepted it."""
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            return file_history(db, room, file, actor)

    @router.get("/projects/{project}")
    def origin_of_code(
        project: str,
        path: str = Query(max_length=400),
        authorization: str = Header(),
    ):
        """The same for one path of a code project."""
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            try:
                known = UUID(project)
            except ValueError as error:
                raise HTTPException(404, "Project unavailable.") from error
            return code_history(db, room, known, path)

    return router
