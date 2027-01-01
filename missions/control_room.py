"""What people need to see at once: the state of the sandbox and everything that waits
for a decision.

Nothing here is stored. Each answer is read from the records in one snapshot, so a page
never mixes two moments. Reading changes nothing, and a decision always goes through the
route that checks it, never through this module."""

from types import SimpleNamespace
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query

from agents import agent_contract, ledger, usage, worker_status
from core.work_records import people_only
from knowledge import shared_memory
from missions import (
    analytics,
    footprint,
    operations,
    planning,
    replay,
    repositories,
    stages,
)
from security import events as security
from security import grants
from security.access_control import protected

DAY = "interval '24 hours'"
FAULTS = list(agent_contract.FAULTS)
NAMED = """coalesce(a.name,'Removed agent')"""


def rows(db, query, values) -> list[dict[str, Any]]:
    return analytics.records(db.execute(query, values))


def number(db, query, values):
    return db.execute(query, values).fetchone()[0]


# ---- What waits for a person -------------------------------------------------------------

# Each kind says what happens after a yes and after a no, in the words of the page.
KINDS = {
    "question": (
        "Question",
        "The agent goes on with your answer.",
        "The task waits. Cancel the run if nobody can answer.",
    ),
    "split": (
        "Split of work",
        "The parts become tasks of this mission, and their agents may start.",
        "No task is made. The agent is told and does the work itself or asks again.",
    ),
    "tool": (
        "Tool permission",
        "The tool runs once, with exactly this input.",
        "The tool does not run. The agent is told and has to find another way.",
    ),
    "cost": (
        "Work of unknown cost",
        "The agent works on this task. Nobody can say here what it will cost.",
        "Nothing starts and nothing is spent. The task waits.",
    ),
    "charge": (
        "Unknown outcome",
        "You enter what the provider charged, and the run can go on.",
        "The reserved amount stays reserved and the task stays where it is.",
    ),
    "result": (
        "Result",
        "The task is finished, and tasks that need it may start.",
        "The agent gets your instructions and works on it again.",
    ),
    "taken": (
        "Finished without a check",
        "You stand for the result, and the mission can be accepted.",
        "The mission cannot be accepted while this result is open.",
    ),
    "code": (
        "Code change",
        "The change becomes the next version of the project.",
        "The project stays as it is. The agent can be asked for another change.",
    ),
    "memory": (
        "Shared memory",
        "Agents may use the record in their work.",
        "The record stays readable for people, and no agent uses it.",
    ),
    "correction": (
        "Correction of shared memory",
        "The new record is used, and the earlier one is marked as replaced.",
        "The earlier record stays in use. The correction is kept as rejected.",
    ),
    "mission": (
        "Mission",
        "The mission is marked as reached. Its records stay.",
        "The mission stays open. Change the objective or add tasks.",
    ),
    "plan": (
        "Proposed plan",
        "The tasks of the plan are added to the mission. No agent starts.",
        "No task is made.",
    ),
    "connection": (
        "Agent without a connection",
        "You make a key, and the owner of the computer starts a worker with it.",
        "Its tasks wait. Give them to another agent.",
    ),
    "tool_change": (
        "Changed tool",
        "You read the new description, enable the tool again and grant it again.",
        "No agent can use the tool.",
    ),
    "member": (
        "Membership",
        "The person gets a key for this sandbox, with the role that you choose.",
        "The person stays outside.",
    ),
    "file": (
        "Access to a restricted file",
        "The member may use every version of the file for up to 24 hours.",
        "The member keeps the permissions that they have now.",
    ),
    "board": (
        "Result on the task board",
        "The task of the chat board is done.",
        "The worker gets it back with your explanation.",
    ),
    "publish": (
        "Publish to GitHub",
        "The worker pushes a new branch with this one change and opens a draft pull request.",
        "Nothing leaves. The change stays on the computer that made it.",
    ),
    "outcome": (
        "Action with an unknown result",
        "You say that you checked and it happened. It is not repeated.",
        "You say that you checked and it did not happen. The agent may ask for it again.",
    ),
    "outbound": (
        "External request",
        "The member may send exactly this request once, within 15 minutes.",
        "Nothing is sent. The member can ask again.",
    ),
}
# These need more than "yes" or "no": somebody has to read them first.
SECURITY = ("member", "file", "tool_change", "connection", "outbound", "publish")


def approvals(db, room, coordinator=True):
    """Every open decision with who asks, why, and what each answer does."""
    found: list[dict[str, Any]] = []

    def add(kind, ref, title, who, why, created, resources=(), **links):
        label, yes, no = KINDS[kind]
        found.append(
            {
                "id": f"{kind}:{ref}",
                "kind": kind,
                "label": label,
                "ref": str(ref),
                "title": title,
                "who": who,
                "why": why,
                "yes": yes,
                "no": no,
                "resources": [str(item) for item in resources if item],
                "created": created,
                "security": kind in SECURITY,
                **links,
            }
        )

    for run in rows(
        db,
        f"""select r.id,r.task,r.state,r.version,r.checkpoint as held,{NAMED} as name,
          t.body->>'title' as title,d.id as split,d.rationale,d.body as parts,
          coalesce((select max(e.created) from work_events e where e.room=r.room
            and e.task=r.task and e.payload->>'run'=r.id::text),r.created) as since
        from agent_runs r join work_tasks t on t.room=r.room and t.key=r.task
        left join agents a on a.room=r.room and a.id=r.agent
        left join agent_delegations d on d.room=r.room and d.run=r.id and d.state='pending'
        where r.room=%s and r.state in ('waiting_for_tool','waiting_for_human','verifying',
          'paused','indeterminate') order by r.created,r.id limit 200""",
        (room,),
    ):
        held, links = run["held"], {"task": run["task"], "run": str(run["id"])}
        links["version"] = run["version"]
        basic = (run["name"], held.get("reason") or "", run["since"])
        state = run["state"]
        if state == "waiting_for_tool":
            if not held.get("tool_review") or held.get("tool_approved"):
                continue
            wanted = held.get("pending_tool") or {}
            add(
                "tool",
                run["id"],
                f"{wanted.get('tool', 'A tool')} for {run['title']}",
                *basic,
                [wanted.get("tool"), f"Task {run['task']}"],
                input=wanted.get("arguments", wanted),
                **links,
            )
        elif state == "waiting_for_human" and run["split"]:
            parts = [part["title"] for part in run["parts"]]
            add(
                "split",
                run["id"],
                run["title"],
                run["name"],
                run["rationale"],
                run["since"],
                parts,
                **links,
            )
        elif state == "waiting_for_human":
            add("question", run["id"], run["title"], *basic, **links)
        elif state == "verifying":
            made = held.get("submission") or {}
            add(
                "result",
                run["id"],
                run["title"],
                run["name"],
                made.get("summary") or "The agent says that the task is done.",
                run["since"],
                [item["name"] for item in made.get("artifacts") or []],
                **links,
            )
        elif state == "indeterminate":
            add("charge", run["id"], run["title"], *basic, **links)
        elif held.get("cost_review"):
            add("cost", run["id"], run["title"], *basic, **links)

    for task in planning.task_rows(db, room):
        if task["status"] == "completed" and not task["accepted"]:
            add(
                "taken",
                task["key"],
                task["title"],
                "A worker",
                "It finished the task by itself. " + (task["result"] or "")[:400],
                None,
                task=task["key"],
                version=task["revision"],
            )
    # A code change waits for people once its agent has nothing left to do on it.
    for item in rows(
        db,
        f"""select w.id,w.task,p.name as project,w.head,w.base,p.version,{NAMED} as name,r.message,
          r.created,exists(select 1 from workspace_checks c where c.room=w.room
            and c.workspace=w.id and c.digest=r.digest and c.state='passed') as tested
        from workspaces w join projects p on p.room=w.room and p.id=w.project
        join workspace_revisions r on r.room=w.room and r.workspace=w.id and r.number=w.head
        left join agents a on a.room=w.room and a.id=w.agent
        where w.room=%s and w.state='open' and w.head>0 and not exists(
          select 1 from agent_runs u where u.room=w.room and u.task=w.task
            and u.state in ('ready','running','waiting_for_tool'))
        order by r.created limit 100""",
        (room,),
    ):
        add(
            "code",
            item["id"],
            f"{item['project']}, revision {item['head']}",
            item["name"],
            item["message"],
            item["created"],
            [
                "Tests passed for exactly this code"
                if item["tested"]
                else "Not tested yet",
                item["base"] != item["version"] and "The project has changed since",
            ],
            task=item["task"],
        )
    for item in rows(
        db,
        f"""select m.number,m.title,m.content,m.category,m.author,a.name,m.relation,m.created,
          t.number as target from shared_memory_now m
        left join agents a on a.room=m.room and m.author='agent:'||a.id
        left join shared_memories t on t.room=m.room and t.id=m.target
        where m.room=%s and m.number in (select number from shared_memory_now
          where room=%s and {shared_memory.WAITING}) order by m.number limit 100""",
        (room, room),
    ):
        fix = item["relation"] in ("corrects", "supersedes")
        add(
            "correction" if fix else "memory",
            f"M-{item['number']}",
            item["title"],
            item["name"] or item["author"],
            item["content"][:400],
            item["created"],
            [item["category"], fix and f"Changes M-{item['target']}"],
        )
    for item in rows(
        db,
        """select id,actor,body,created from plan_proposals p where room=%s and state='pending'
        and mission_revision=(select revision from primary_missions m where m.room=p.room)
        order by created limit 50""",
        (room,),
    ):
        plan = item["body"]
        titles = [task.get("title", "") for task in plan.get("tasks", [])]
        add(
            "plan",
            item["id"],
            f"{len(titles)} tasks",
            item["actor"],
            plan.get("rationale") or plan.get("reason") or "A plan for the mission.",
            item["created"],
            titles[:8],
        )
    # The chat board has its own review, which only the member who made the task gives.
    for item in rows(
        db,
        """select id,body from tasks where room=%s and body->>'status'='review'
        order by updated limit 50""",
        (room,),
    ):
        task = item["body"]
        add(
            "board",
            item["id"],
            task["title"],
            task["assignee"],
            (task.get("result") or "")[:400],
            None,
            [f"{task['owner']} approves it on the task board"],
        )
    for item in rows(
        db,
        """select x.id,x.tool,x.task,x.finished,coalesce(a.name,'Removed agent') as name
        from tool_executions x left join agents a on a.room=x.room and a.id=x.agent
        where x.room=%s and x.state='indeterminate' order by x.finished,x.id limit 50""",
        (room,),
    ):
        add(
            "outcome",
            item["id"],
            f"{item['tool']} for task {item['task']}",
            item["name"],
            "The connection failed while it ran, so it may or may not have happened.",
            item["finished"],
            [item["tool"], f"Task {item['task']}"],
            task=item["task"],
        )
    add_mission(db, room, add)
    if coordinator:
        for (
            run,
            head,
            repository,
            branch,
            task,
            title,
            accepted,
            name,
            error,
            conflicts,
            updated,
            capable,
        ) in repositories.publishable(db, room):
            add(
                "publish",
                run,
                f"{title} to {repository}",
                name,
                f"{accepted} accepted the result. Publishing is a separate decision.",
                updated,
                [
                    branch,
                    f"Commit {head[:12]}",
                    conflicts and f"Conflicts in {conflicts} files",
                    error and f"The last try failed: {error}",
                ],
                task=task,
                version=head,
                places=repositories.places(capable),
            )
        add_security(db, room, add)
    objective = (planning.mission(db, room) or {}).get("objective", "")[:200]
    for item in found:
        item["mission"] = objective
    order = {kind: place for place, kind in enumerate(KINDS)}
    return sorted(found, key=lambda item: order[item["kind"]])


def add_mission(db, room, add):
    mission = planning.mission(db, room)
    tasks = planning.task_rows(db, room)
    if not mission or number(
        db,
        "select coalesce(accepted_revision=revision,false) from primary_missions where room=%s",
        (room,),
    ):
        return
    done = [task for task in tasks if task["status"] == "completed"]
    left = any(task["status"] not in ("completed", "cancelled") for task in tasks)
    if done and not left and all(task["accepted"] for task in done):
        add(
            "mission",
            mission["revision"],
            mission["objective"][:200],
            "CostraMesh",
            f"All {len(done)} results are accepted. Only a person can say that the "
            "objective is reached.",
            None,
            version=mission["revision"],
        )


def add_security(db, room, add):
    """Decisions about who and what may reach this sandbox."""
    for item in rows(
        db,
        """select a.id,a.name,a.owner,count(t.key) as tasks,
          exists(select 1 from gateway_credentials c where c.room=a.room and c.agent=a.id) as had
        from agents a left join work_tasks t on t.room=a.room and t.body->>'assignee'=a.id::text
          and t.status not in ('completed','cancelled')
        where a.room=%s and a.shared and not a.paused and a.config->>'provider'='external'
          and not exists(select 1 from gateway_credentials c where c.room=a.room
            and c.agent=a.id and c.revoked is null and c.expires>clock_timestamp())
        group by a.room,a.id,a.name,a.owner order by a.name limit 50""",
        (room,),
    ):
        why = (
            "Its worker keys have expired or were withdrawn."
            if item["had"]
            else "No worker key was ever made for it."
        )
        if item["tasks"]:
            why += f" {item['tasks']} open tasks wait for it."
        add(
            "connection",
            item["id"],
            item["name"],
            item["owner"],
            why,
            None,
            ["A key for one agent in this sandbox", "It can be withdrawn at any time"],
            agent=str(item["id"]),
        )
    for item in rows(
        db,
        """select t.id,t.server,t.description,count(g.agent) as lost from registered_tools t
        join tool_grants g on g.room=t.room and g.tool=t.id and g.version<>t.version
        where t.room=%s and t.available group by t.room,t.id,t.server,t.description
        order by t.id limit 50""",
        (room,),
    ):
        add(
            "tool_change",
            item["id"],
            item["id"],
            item["server"],
            "The server changed this tool, so the permissions for it ended.",
            None,
            [f"{item['lost']} agents had it", item["description"][:200]],
        )
    for item in rows(
        db,
        """select id,plugin,applicant,params,reason,created from outbound_requests
        where room=%s and state='pending' and expires>clock_timestamp()
        order by created,id limit 50""",
        (room,),
    ):
        hosted = item["plugin"] == "hosted"
        add(
            "outbound",
            item["id"],
            "Send a prompt to OpenAI" if hosted else "Look up a GitHub repository",
            item["applicant"],
            item["reason"],
            item["created"],
            [
                "It leaves this server",
                hosted and "It can cost money, outside the mission budget",
                *[f"{name}: {value}" for name, value in item["params"].items()],
            ],
            applicant=item["applicant"],
        )
    for item in rows(
        db,
        """select id,name,created from membership_requests where room=%s and state='requested'
        and expires>now() order by created,id limit 50""",
        (room,),
    ):
        add(
            "member",
            item["id"],
            item["name"],
            item["name"],
            "They used an invitation code. Check with the person that it was them.",
            item["created"],
            ["Everything that the chosen role may see and do"],
        )
    for item in rows(
        db,
        """select q.id,f.name,q.applicant,q.permission,q.reason
        from file_requests q join files f on f.room=q.room and f.id=q.fid
        where q.room=%s and q.state='pending' and q.expires>now() limit 50""",
        (room,),
    ):
        add(
            "file",
            item["id"],
            item["name"],
            item["applicant"],
            item["reason"],
            None,
            [f"Permission to {item['permission']} the file"],
        )


# ---- The first page -----------------------------------------------------------------------


def crew(db, room, actor):
    """Who is here, in the six states of the agent contract. A private agent is shown to
    its owner only."""
    models = worker_status.capacity(db)
    held: dict[UUID, list[str]] = {}
    for agent, task in db.execute(
        """select agent,task from agent_runs where room=%s
        and state in ('running','waiting_for_tool') order by created""",
        (room,),
    ):
        held.setdefault(agent, []).append(task)
    # One read for all agents, so the page costs the same with one agent or with twenty.
    # The full proof of each capability stays on the agent's own page.
    found = []
    for row in rows(
        db,
        """with mine as (
            select id,name,shared,paused,config from agents
            where room=%(room)s and (shared or owner=%(actor)s) order by name,id limit 100),
          keys as (
            select agent,bool_or(revoked is null and expires>clock_timestamp()) as live
            from gateway_credentials where room=%(room)s group by agent),
          online as (
            select w.agent,coalesce(sum(w.slots),0) as slots from gateway_workers w
            join gateway_credentials c on c.room=w.room and c.id=w.credential
            where w.room=%(room)s and c.revoked is null and c.expires>clock_timestamp()
              and w.heartbeat>clock_timestamp()-interval '45 seconds' group by w.agent),
          load as (
            select agent,count(*) filter(where state='running') as running,
              count(*) filter(where state='ready') as queued,
              count(*) filter(where state=any(%(waiting)s)) as waiting
            from agent_runs where room=%(room)s group by agent)
          select m.id,m.name,m.shared,m.paused,m.config,c.agent is not null as provider_key,
            k.agent is not null as issued,coalesce(k.live,false) as live,
            o.agent is not null as online,coalesce(o.slots,0) as slots,
            coalesce(l.running,0) as running,coalesce(l.queued,0) as queued,
            coalesce(l.waiting,0) as waiting
          from mine m
          left join agent_credentials c on c.room=%(room)s and c.agent=m.id
          left join keys k on k.agent=m.id left join online o on o.agent=m.id
          left join load l on l.agent=m.id order by m.name,m.id""",
        {"room": room, "actor": actor, "waiting": list(agent_contract.WAITING)},
    ):
        outside = row["config"]["provider"] == "external"
        reader = SimpleNamespace(
            outside=outside,
            issued=row["issued"],
            awake=row["online"]
            if outside
            else row["provider_key"]
            or row["config"]["provider"] in ("deterministic", "ollama"),
            config=row["config"],
            agent={
                "paused": row["paused"],
                "shared": row["shared"],
                "key": row["live"] if outside else row["provider_key"],
            },
        )
        load = {name: row[name] for name in ("running", "queued", "waiting")}
        load["slots"] = int(row["slots"]) if outside else 1
        state, reason = agent_contract.presence(reader, load, models)
        found.append(
            {
                "agent": row["id"],
                "name": row["name"],
                "shared": row["shared"],
                "state": state,
                "reason": reason,
                "tasks": held.get(row["id"], []),
                **load,
            }
        )
    return found


def board(db, room):
    """Every task with who holds it, what it waits for and what went wrong."""
    known = footprint.names(db, room)
    last = {
        row["task"]: row
        for row in rows(
            db,
            """select distinct on (r.task) r.task,r.id as run,r.agent,r.state,r.created,
              r.checkpoint->>'reason' as reason,r.checkpoint->>'progress' as progress,
              (select count(*) from agent_run_steps s join agent_runs o on o.room=s.room
                and o.id=s.run where s.room=r.room and o.task=r.task) as tries,
              (select count(*) from agent_run_steps s join agent_runs o on o.room=s.room
                and o.id=s.run where s.room=r.room and o.task=r.task
                and s.state=any(%s)) as lost
            from agent_runs r where r.room=%s order by r.task,r.created desc,r.id""",
            (FAULTS, room),
        )
    }
    tasks = planning.task_rows(db, room)
    state = {task["key"]: task["status"] for task in tasks}
    found = []
    for task in tasks:
        run = last.get(task["key"]) or {}
        missing = [key for key in task["depends_on"] if state.get(key) != "completed"]
        blocker = ""
        if task["status"] in ("blocked", "failed"):
            blocker = run.get("reason") or task["result"] or "No reason was given."
        elif task["status"] == "waiting" and missing:
            blocker = "Waits for " + ", ".join(missing)
        elif task["status"] == "waiting" and not task.get("assignee"):
            blocker = "Nobody is assigned."
        who = str(run.get("agent") or task.get("assignee") or "")
        found.append(
            {
                "key": task["key"],
                "title": task["title"],
                "status": task["status"],
                "stage": task["stage"],
                "accepted": task["accepted"],
                "depends_on": task["depends_on"],
                "missing": missing,
                "assignee": task.get("assignee"),
                "agent": who or None,
                "name": known.get(who, "Removed agent") if who else None,
                "run": run.get("run"),
                "run_state": run.get("state"),
                "progress": run.get("progress")
                if run.get("state") == "running"
                else None,
                "attempts": run.get("tries", 0),
                "lost_attempts": run.get("lost", 0),
                "blocker": blocker,
            }
        )
    return found


def standing(db, room):
    """The mission as it is now, or nothing."""
    mission = planning.mission(db, room)
    if not mission:
        return None
    row = db.execute(
        """select m.halted,m.accepted_revision=m.revision,m.accepted_by,v.actor,v.created
        from primary_missions m join primary_mission_versions v using(room,revision)
        where m.room=%s""",
        (room,),
    ).fetchone()
    accepted = bool(row[1])
    return {
        "revision": mission["revision"],
        "objective": mission["objective"],
        "constraints": mission.get("constraints") or "",
        "mode": mission.get("mode", "manual"),
        "halted": row[0],
        "accepted": accepted,
        "accepted_by": row[2] if accepted else None,
        "actor": row[3],
        "created": row[4],
    }


def money(db, room):
    """Spending next to the limit that is fullest. Kinds of cost stay apart."""
    limits = ledger.limits(db, room, every=True)
    top = max(limits, key=ledger.share, default=None)
    basis = dict(
        db.execute(
            """select basis,sum(amount_usd) from usage_records where room=%s
            and basis in ('reported','estimated') group by basis""",
            (room,),
        ).fetchall()
    )
    tokens = usage.report(db, room)
    return {
        "reported_usd": basis.get("reported"),
        "estimated_usd": basis.get("estimated"),
        "unknown_attempts": number(
            db,
            """select count(*) from usage_records where room=%s and amount_usd is null
            and state<>'released'""",
            (room,),
        ),
        "token_limit": tokens["token_limit"],
        "used_tokens": tokens["charged_tokens"] + tokens["reserved_tokens"],
        "fullest": top
        and {
            "scope": top["scope"],
            "subject": top["subject"],
            "percent": int(ledger.share(top) * 100),
        },
        "warnings": [
            {
                "scope": item["scope"],
                "subject": item["subject"],
                "percent": int(ledger.share(item) * 100),
                "reached": ledger.share(item) >= 1,
            }
            for item in limits
            if ledger.share(item) * 100 >= item["warn_percent"]
        ],
    }


def story(db, room, most=8):
    """The latest events that mean something to a person, newest first."""
    quiet = ("agent.run.progress", "agent.context.provided", "memory.retrieved")
    return [
        item
        for item in footprint.entries(db, room, most=60)
        if item["groups"] and item["kind"] not in quiet
    ][:most]


def history(db, room):
    known = footprint.names(db, room)
    contributions = rows(
        db,
        f"""select r.agent,{NAMED} as name,count(*) as accepted,max(e.created) as latest
        from work_events e join agent_runs r on r.room=e.room and r.id::text=e.payload->>'run'
        left join agents a on a.room=r.room and a.id=r.agent
        where e.room=%s and e.kind='agent.run.decision' and e.payload->>'action'='accept'
          and e.created>clock_timestamp()-interval '30 days'
        group by r.agent,a.name order by latest desc limit 6""",
        (room,),
    )
    return {
        "missions": finished(db, room)[:5],
        "results": rows(
            db,
            f"""select e.task as key,t.body->>'title' as title,e.actor as by,e.created as at,
              {NAMED} as name from work_events e
            join work_tasks t on t.room=e.room and t.key=e.task and t.status='completed'
            left join agent_runs r on r.room=e.room and r.id::text=e.payload->>'run'
            left join agents a on a.room=r.room and a.id=r.agent
            where e.room=%s and ((e.kind='agent.run.decision' and e.payload->>'action'='accept')
              or e.kind='task.accepted') order by e.cursor desc limit 6""",
            (room,),
        ),
        "contributions": contributions,
        "memory": [
            {
                **item,
                "id": f"M-{item['number']}",
                "name": known.get(item["author"].removeprefix("agent:"), "")
                or item["author"],
            }
            for item in rows(
                db,
                """select number,title,category,state,author,created from shared_memory_now
                where room=%s and state<>'erased' order by number desc limit 6""",
                (room,),
            )
        ],
    }


def finished(db, room):
    return rows(
        db,
        """select (e.payload->>'revision')::int as revision,e.actor as by,e.created as at,
          v.content->>'objective' as objective from work_events e
        join primary_mission_versions v on v.room=e.room
          and v.revision=(e.payload->>'revision')::int
        where e.room=%s and e.kind='mission.completed' order by e.cursor desc limit 50""",
        (room,),
    )


# The way from an empty sandbox to a first result. Each step says what it means, because
# the words "agent", "role" and "permission" are new to somebody on the first day.
SETUP = (
    (
        "agent",
        "Add an agent",
        "Agents",
        (
            "An agent is a model or a program that does tasks. Its role and instructions say "
            "what it should do, and they give no permission. Permissions and tools say what "
            "it may do, and you choose them when you add it."
        ),
    ),
    (
        "ready",
        "Get it ready",
        "Agents",
        (
            "Save a service key for a hosted model, or connect the program on your computer. "
            "Open the agent and press Check setup when it is not ready."
        ),
    ),
    (
        "mission",
        "Write the objective",
        "Missions",
        "What should be reached, and what must be kept to.",
    ),
    (
        "task",
        "Add a task",
        "Tasks",
        "One piece of work with a way to tell that it is done, given to one agent.",
    ),
    (
        "accepted",
        "Accept a result",
        "Approvals",
        "Nothing counts as done until a person accepts it.",
    ),
)


def setup(agents, mission, tasks):
    done = {
        "agent": bool(agents),
        "ready": any(agent["state"] in ("available", "busy") for agent in agents),
        "mission": bool(mission),
        "task": bool(tasks),
        "accepted": any(task["accepted"] for task in tasks),
    }
    return [
        {"step": step, "label": label, "page": page, "text": text, "done": done[step]}
        for step, label, page, text in SETUP
    ]


def overview(db, room, coordinator, actor):
    tasks, agents = board(db, room), crew(db, room, actor)
    waiting = approvals(db, room, coordinator)
    mission = standing(db, room)
    count = [task["status"] for task in tasks]
    return {
        "mission": mission,
        "setup": setup(agents, mission, tasks),
        "status": {
            # A sandbox has one mission at a time. Its revisions are on the missions page.
            "missions": int(
                bool(mission and not mission["accepted"] and not mission["halted"])
            ),
            "running": count.count("running"),
            "blocked": sum(task["stage"] in ("blocked", "failed") for task in tasks),
            "completed": count.count("completed"),
            "accepted": sum(bool(task["accepted"]) for task in tasks),
            "tasks": len(tasks) - count.count("cancelled"),
            "agents": len(agents),
            "available": sum(agent["state"] == "available" for agent in agents),
            "busy": sum(agent["state"] == "busy" for agent in agents),
            "approvals": len(waiting),
        },
        "tasks": tasks,
        "agents": agents,
        "approvals": waiting,
        "budget": money(db, room) if coordinator else None,
        "security": [
            {name: item[name] for name in ("id", "at", "kind", "actor", "subject")}
            for item in security_alerts(db, room)
        ]
        if coordinator
        else [],
        "events": story(db, room),
        "history": history(db, room),
    }


def security_alerts(db, room):
    recent = number(
        db,
        f"""select coalesce(min(id),0) from security_events where room=%s and refused
        and at>clock_timestamp()-{DAY}""",
        (room,),
    )
    if not recent:
        return []
    return [
        item
        for item in security.events(db, room, None, True, 5)
        if item["id"] >= recent
    ]


# ---- Execution monitor --------------------------------------------------------------------


def workers(db, room):
    """The connected programs. Model workers and API processes serve every sandbox."""
    outside = rows(
        db,
        """select w.instance,w.agent,a.name,w.runtime,w.version,w.slots,w.heartbeat,
          w.connected,w.connections-1 as reconnections,c.label,c.expires,
          w.details->'environment' as environment,
          c.revoked is null and c.expires>clock_timestamp() as allowed,
          coalesce(w.heartbeat>clock_timestamp()-interval '45 seconds',false)
            and c.revoked is null and c.expires>clock_timestamp() as online,
          (select count(*) from agent_runs r where r.room=w.room and r.agent=w.agent
            and r.state='running') as running
        from gateway_workers w join agents a on a.room=w.room and a.id=w.agent
        join gateway_credentials c on c.room=w.room and c.id=w.credential
        where w.room=%s and w.heartbeat>clock_timestamp()-interval '7 days'
        order by online desc,w.heartbeat desc nulls last limit 100""",
        (room,),
    )
    return {
        "agents": [
            {
                **{key: value for key, value in item.items() if key != "environment"},
                "isolation": (item["environment"] or {}).get("isolation", "unknown"),
                "commands": (item["environment"] or {}).get("commands"),
            }
            for item in outside
        ],
        "models": rows(
            db,
            """select kind,concurrency as lanes,seen,
              seen>clock_timestamp()-interval '20 seconds' as online
            from worker_heartbeats order by seen desc limit 20""",
            (),
        ),
        "api": number(
            db,
            """select count(*) from api_processes
            where seen>clock_timestamp()-interval '30 seconds'""",
            (),
        ),
    }


def monitor(db, room):
    running = rows(
        db,
        f"""select r.id as run,r.task,r.agent,{NAMED} as name,s.step as attempt,s.started,
          extract(epoch from clock_timestamp()-s.started)::float8 as seconds,r.deadline,
          r.deadline<clock_timestamp() as overdue,r.checkpoint->>'progress' as progress,
          coalesce(nullif(s.route->>'runtime',''),'native') as runtime,
          coalesce(r.settings->'external'->>'access','read') as access,
          coalesce((r.settings->'external'->>'commands')::boolean,false) as commands,
          coalesce((r.settings->'external'->>'isolated')::boolean,false) as isolated,
          u.reserved_tokens,u.reserved_usd,u.most_seconds
        from agent_runs r join agent_run_steps s on s.room=r.room and s.run=r.id
          and s.state='running'
        left join agents a on a.room=r.room and a.id=r.agent
        left join usage_records u on u.room=s.room and u.run=s.run and u.step=s.step
        where r.room=%s order by s.started limit 100""",
        (room,),
    )
    containers = rows(
        db,
        """select 'tool' as kind,tool as what,task,state,started,deadline from tool_executions
          where room=%(room)s and state in ('queued','running')
        union all select 'code test',c.profile,w.task,c.state,c.created,c.deadline
          from workspace_checks c join workspaces w on w.room=c.room and w.id=c.workspace
          where c.room=%(room)s and c.state in ('queued','running')
        union all select 'file check',profile,task,state,created,deadline
          from artifact_checks where room=%(room)s and state in ('queued','running')
        order by 5 nulls last limit 100""",
        {"room": room},
    )
    queued = rows(
        db,
        f"""select r.id as run,r.task,r.agent,{NAMED} as name,r.created,
          r.checkpoint->>'reason' as reason,
          extract(epoch from clock_timestamp()-r.created)::float8 as seconds
        from agent_runs r left join agents a on a.room=r.room and a.id=r.agent
        where r.room=%s and r.state='ready' order by r.created limit 100""",
        (room,),
    )
    failed = rows(
        db,
        f"""select r.id as run,r.task,{NAMED} as name,s.step as attempt,s.state,s.started,
          coalesce(s.receipt->>'reason',s.receipt->>'error',r.checkpoint->>'reason') as reason,
          coalesce(nullif(s.route->>'runtime',''),'native') as runtime
        from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
        left join agents a on a.room=r.room and a.id=r.agent
        where s.room=%s and s.state=any(%s) and s.started>clock_timestamp()-{DAY}
        order by s.started desc limit 50""",
        (room, FAULTS),
    )
    return {
        "mission": standing(db, room),
        "workers": workers(db, room),
        "running": running,
        "programs": containers,
        "queued": queued,
        "failed": failed,
        "tasks": dict(
            db.execute(
                "select status,count(*) from work_tasks where room=%s group by status",
                (room,),
            ).fetchall()
        ),
        "state": operations.room_state(db, room),
        "today": rows(
            db,
            f"""select count(*) as attempts,
              coalesce(sum(input_tokens+output_tokens),0)::bigint as tokens,
              coalesce(sum(extract(epoch from coalesce(closed,clock_timestamp())-created)),0)::float8
                as seconds,
              sum(amount_usd) filter(where basis='reported') as reported_usd,
              sum(amount_usd) filter(where basis='estimated') as estimated_usd
            from usage_records where room=%s and state<>'released'
              and created>clock_timestamp()-{DAY}""",
            (room,),
        )[0],
    }


# ---- Missions and agents ------------------------------------------------------------------


def missions(db, room, before=None, only=None):
    """Every objective that this sandbox has had, newest first, 100 at a time."""
    now = standing(db, room)
    # The live state is the one column. An earlier objective keeps its last decision.
    accepted = {
        revision: {"by": actor, "at": created, "reopened": reopened}
        for revision, actor, created, reopened in db.execute(
            """select distinct on (revision) revision,actor,created,reopened
            from mission_acceptances where room=%s order by revision,created desc""",
            (room,),
        )
    }
    # Decisions from before they were recorded are only known from their events.
    for item in rows(
        db,
        """select (payload->>'revision')::int as revision,actor as by,created as at
        from work_events where room=%s and kind='mission.completed'
          and not payload ? 'decision' order by cursor""",
        (room,),
    ):
        accepted.setdefault(
            item["revision"], {"by": item["by"], "at": item["at"], "reopened": None}
        )
    found = rows(
        db,
        """select * from (select v.revision,v.actor,v.created,
            v.content->>'objective' as objective,v.content->>'mode' as mode,
            lead(v.created) over(order by v.revision) as until
          from primary_mission_versions v where v.room=%s) all_revisions
        where (%s::int is null or revision<%s) and (%s::int is null or revision=%s)
        order by revision desc limit 100""",
        (room, before, before, only, only),
    )
    for item in found:
        done = accepted.get(item["revision"])
        current = now and item["revision"] == now["revision"]
        live = current and now["accepted"]
        item["accepted"] = (
            {"by": done["by"], "at": done["at"]}
            if done and (live or not current and not done["reopened"])
            else None
        )
        item["reopened"] = bool(done and done["reopened"] and not item["accepted"])
        item["state"] = (
            "completed"
            if item["accepted"]
            else "replaced"
            if item["until"]
            else "stopped"
            if now and now["halted"]
            else "active"
        )
    return found


def accepted_files(db, room, entries, known):
    """The accepted file versions. Those that no run returned have no more history."""
    made = {(str(one["file"]), one["version"]): one for one in known}
    found = []
    for entry in entries:
        for file in entry.get("files", []):
            place = (str(file.get("file") or file.get("id")), file["version"])
            row = db.execute(
                """select f.name,v.created from versions v join files f using(room,id)
                where v.room=%s and v.id=%s and v.version=%s""",
                (room, *place),
            ).fetchone()
            if not row:
                continue  # Erased since. The record still names it.
            found.append(
                made.get(place)
                or {
                    "file": place[0],
                    "version": place[1],
                    "name": row[0],
                    "created": row[1],
                    "task": entry["task"],
                    "tests": [],
                    "accepted": {"by": entry["accepted_by"]},
                }
            )
    return found


def mission(db, room, revision):
    """One mission for its tabs. An earlier one shows the work done while it was valid."""
    item = next(iter(missions(db, room, only=revision)), None)
    if not item:
        raise HTTPException(404, "There is no such mission.")
    item["constraints"] = (
        number(
            db,
            """select content->>'constraints' from primary_mission_versions
            where room=%s and revision=%s""",
            (room, revision),
        )
        or ""
    )
    span = {"room": room, "from": item["created"], "until": item["until"]}
    during = "between %(from)s and coalesce(%(until)s::timestamptz,'infinity')"
    tasks = board(db, room)
    if item["until"]:
        touched = {
            key
            for (key,) in db.execute(
                f"""select distinct task from work_events where room=%(room)s
                and task is not null and created {during}""",
                span,
            )
        }
        tasks = [task for task in tasks if task["key"] in touched]
    record = db.execute(
        """select manifest from mission_acceptances where room=%s and revision=%s
        order by created desc limit 1""",
        (room, revision),
    ).fetchone()
    item["history"] = "current" if not item["until"] else "partial"
    if record and (item["until"] or item["accepted"]):
        # Show what was accepted, with the names and versions it had then.
        now = {task["key"]: task for task in tasks}
        tasks = [
            {
                "depends_on": [],
                **now.get(entry["task"], {}),
                "key": entry["task"],
                "title": entry["title"],
                "status": entry["state"],
                "revision": entry["revision"],
                "accepted": entry["accepted_by"],
                "stage": stages.of_mission(
                    entry["state"], None, entry["accepted_by"], True
                ),
                "changed": now.get(entry["task"], {}).get("revision")
                != entry["revision"],
            }
            for entry in record[0]["tasks"]
        ]
        item["history"] = "recorded"
        item["record"] = record[0]
    keys = {task["key"] for task in tasks}
    span["keys"] = list(keys)
    files = [
        {**one, "task": key}
        for key in sorted(keys)
        for one in footprint.produced(db, room, key)["files"]
    ]
    if item["history"] == "recorded":
        files = accepted_files(db, room, item["record"]["tasks"], files)
    code = rows(
        db,
        f"""select w.id,w.task,p.name as project,w.state,w.head,w.base,{NAMED} as name
        from workspaces w join projects p on p.room=w.room and p.id=w.project
        left join agents a on a.room=w.room and a.id=w.agent
        where w.room=%(room)s and w.task=any(%(keys)s) order by w.created""",
        span,
    )
    if item["history"] == "recorded":
        # The same task may have newer code by now. Only what was accepted belongs here.
        heads = {
            str(entry["workspace"]["id"]): entry["workspace"]["revision"]
            for entry in item["record"]["tasks"]
            if entry.get("workspace")
        }
        code = [
            {**one, "head": heads[str(one["id"])]}
            for one in code
            if str(one["id"]) in heads
        ]
    return {
        **item,
        "tasks": tasks,
        "files": files,
        "code": code,
        "agents": rows(
            db,
            f"""select r.agent,{NAMED} as name,m.role,count(distinct r.task) as tasks,
              count(distinct r.id) filter(where r.state='completed') as completed,
              count(distinct r.id) filter(where r.state='failed') as failed,
              array_agg(distinct r.task) as keys
            from agent_runs r left join agents a on a.room=r.room and a.id=r.agent
            left join mission_roles m on m.room=r.room and m.agent=r.agent
            where r.room=%(room)s and r.task=any(%(keys)s) and r.created {during}
            group by r.agent,a.name,m.role order by a.name""",
            span,
        ),
        "usage": rows(
            db,
            f"""select u.task,u.agent,{NAMED} as name,u.runtime,count(*) as attempts,
              coalesce(sum(u.input_tokens+u.output_tokens),0)::bigint as tokens,
              sum(u.amount_usd) filter(where u.basis='reported') as reported_usd,
              sum(u.amount_usd) filter(where u.basis='estimated') as estimated_usd,
              count(*) filter(where u.amount_usd is null) as unknown,
              sum(extract(epoch from coalesce(u.closed,clock_timestamp())-u.created))::float8
                as seconds
            from usage_records u left join agents a on a.room=u.room and a.id=u.agent
            where u.room=%(room)s and u.state<>'released' and u.created {during}
            group by u.task,u.agent,a.name,u.runtime order by u.task,a.name""",
            span,
        ),
    }


def performance(db, room, agent):
    """How an agent has worked so far. Counts, not a judgement."""
    row = rows(
        db,
        """select count(*) filter(where state='completed') as accepted,
          count(*) filter(where state='failed') as failed,
          count(*) filter(where state='cancelled') as cancelled,
          count(*) filter(where state not in ('completed','failed','cancelled')) as open
        from agent_runs where room=%s and agent=%s""",
        (room, agent),
    )[0]
    tries = rows(
        db,
        """select count(*) as attempts,count(*) filter(where s.state=any(%s)) as lost,
          avg((s.receipt->>'elapsed_ms')::float8/1000)
            filter(where s.state='completed') as seconds
        from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
        where s.room=%s and r.agent=%s""",
        (FAULTS, room, agent),
    )[0]
    spent = rows(
        db,
        """select coalesce(sum(input_tokens+output_tokens),0)::bigint as tokens,
          sum(amount_usd) filter(where basis='reported') as reported_usd,
          sum(amount_usd) filter(where basis='estimated') as estimated_usd,
          count(*) filter(where amount_usd is null and state<>'released') as unknown
        from usage_records where room=%s and agent=%s""",
        (room, agent),
    )[0]
    ended = row["accepted"] + row["failed"]
    return {
        **row,
        **tries,
        **spent,
        "success": row["accepted"] / ended if ended else None,
        "tasks": rows(
            db,
            """select r.id as run,r.task,t.body->>'title' as title,r.state,r.created,
              r.checkpoint->>'reason' as reason,
              (select count(*) from agent_run_steps s where s.room=r.room and s.run=r.id)
                as attempts,
              (select sum((s.receipt->>'elapsed_ms')::float8/1000) from agent_run_steps s
                where s.room=r.room and s.run=r.id) as seconds
            from agent_runs r join work_tasks t on t.room=r.room and t.key=r.task
            where r.room=%s and r.agent=%s order by r.created desc,r.id limit 15""",
            (room, agent),
        ),
        "memory": [
            {**item, "id": f"M-{item['number']}"}
            for item in rows(
                db,
                """select number,title,category,state,created from shared_memory_now
                where room=%s and author=%s and state<>'erased'
                order by number desc limit 8""",
                (room, f"agent:{agent}"),
            )
        ],
        "events": [
            item
            for item in footprint.entries(db, room, agent=str(agent), most=40)
            if item["groups"]
        ][:15],
    }


# ---- What was decided ---------------------------------------------------------------------

# Each record that says a person decided something, and the words for it.
DECIDED = {
    "agent.run.accept": "Accepted a result",
    "agent.run.revise": "Asked for changes to a result",
    "agent.run.answer": "Answered a question",
    "agent.run.cancel": "Cancelled a run",
    "agent.run.retry": "Started a run again",
    "agent.run.reconcile": "Entered an unknown outcome",
    "agent.run.approve_cost": "Allowed work of unknown cost",
    "agent.tool.approved": "Allowed a tool",
    "agent.tool.rejected": "Refused a tool",
    "agent.delegation.accepted": "Accepted a split of work",
    "agent.delegation.rejected": "Refused a split of work",
    "plan.accepted": "Accepted a plan",
    "plan.rejected": "Rejected a plan",
    "task.accepted": "Accepted a result",
    "task.answered": "Answered a question",
    "mission.completed": "Accepted the mission",
    "task.approve": "Accepted a board result",
    "task.revise": "Sent a board result back",
    "workspace.approve": "Approved a code change",
    "workspace.reject": "Rejected a code change",
    "workspace.request_changes": "Asked for changes to code",
    "memory.verified": "Confirmed a shared record",
    "memory.rejected": "Rejected a shared record",
    "memory.superseded": "Replaced a shared record",
    "membership.approved": "Let a person in",
    "membership.rejected": "Turned a person down",
    "file.approved": "Allowed access to a file",
    "file.declined": "Refused access to a file",
    "file.revoked": "Ended access to a file",
    "agent.change.publish_approved": "Sent a change to GitHub",
    "agent.change.publish_declined": "Kept a change from GitHub",
    "agent.change.publish_withdrawn": "Took back the approval to publish",
    "agent.tool.checked": "Checked an action with an unknown result",
    "outbound.approved": "Approved an external request",
    "outbound.declined": "Declined an external request",
    "outbound.cancelled": "Withdrew an approval",
}
# Decisions about who and what may reach the sandbox are shown to coordinators only.
PRIVATE = ("membership.", "file.", "outbound.")


def decisions(db, room, coordinator, most=100):
    """The latest decisions of people, newest first. They are read from the records that
    each decision already writes, so history from before this page is there too."""
    kinds = [kind for kind in DECIDED if coordinator or not kind.startswith(PRIVATE)]
    found = rows(
        db,
        """select * from (
          select case when e.kind='agent.run.decision'
              then 'agent.run.'||(e.payload->>'action') else e.kind end as kind,
            e.actor as by,e.created as at,e.task as task,
            coalesce(t.body->>'title',e.payload->>'tool','') as about,
            coalesce(e.payload->>'reason',e.payload->>'note','') as note
          from work_events e left join work_tasks t on t.room=e.room and t.key=e.task
          where e.room=%(room)s and e.actor not like 'agent:%%'
          union all
          select 'memory.'||d.state,d.actor,d.created,null,m.title,d.basis
          from shared_memory_decisions d
          join shared_memories m on m.room=d.room and m.id=d.memory
          where d.room=%(room)s and d.actor_kind='person'
          union all
          select split_part(action,' ',1),actor,at,null,
            substr(action,length(split_part(action,' ',1))+2),''
          from audit where room=%(room)s
        ) found where kind=any(%(kinds)s) order by at desc limit %(most)s""",
        {"room": room, "kinds": kinds, "most": most},
    )
    for item in found:
        item["label"] = DECIDED[item["kind"]]
        # A file or an external request is recorded by its ID, which says nothing.
        if item["kind"] in ("task.approve", "task.revise"):
            row = db.execute(
                "select body->>'title' from tasks where room=%s and id=%s",
                (room, item["about"]),
            ).fetchone()
            item["about"] = row[0] if row else ""
        if item["kind"].startswith(("file.", "outbound.")):
            item["about"] = request_subject(db, room, item["kind"], item["about"])
    return found


def request_subject(db, room, kind, ref):
    query = (
        """select q.applicant||': '||f.name from file_requests q
        join files f on f.room=q.room and f.id=q.fid where q.room=%s and q.id=%s"""
        if kind.startswith("file.")
        else """select applicant||': '||reason from outbound_requests
        where room=%s and id=%s"""
    )
    row = db.execute(query, (room, ref)).fetchone()
    return row[0] if row else ""


def routes(access):
    router = APIRouter(prefix="/office")

    def reader(db, room, actor):
        protected(db, room)
        people_only(db, room, actor)
        return grants.reviewer(db, room, actor)

    @router.get("/overview")
    def first_page(authorization: str = Header()):
        """The state of the sandbox. Money and security are for coordinators."""
        with access(authorization, "read") as (db, room, actor):
            return overview(db, room, reader(db, room, actor), actor)

    @router.get("/approvals")
    def inbox(authorization: str = Header()):
        """Everything that waits for a person, in the order in which it blocks work."""
        with access(authorization, "read") as (db, room, actor):
            return approvals(db, room, reader(db, room, actor))

    @router.get("/decisions")
    def decided(authorization: str = Header()):
        """What people decided here, newest first."""
        with access(authorization, "read") as (db, room, actor):
            return decisions(db, room, reader(db, room, actor))

    @router.get("/monitor")
    def operations_page(authorization: str = Header()):
        with access(authorization, "mission.observe") as (db, room, actor):
            reader(db, room, actor)
            return monitor(db, room)

    @router.get("/missions")
    def objectives(authorization: str = Header(), before: int | None = None):
        with access(authorization, "read") as (db, room, actor):
            reader(db, room, actor)
            return missions(db, room, before)

    @router.get("/missions/{revision}")
    def one_mission(revision: str, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            coordinator = reader(db, room, actor)
            if not revision.isdecimal() or len(revision) > 9:
                raise HTTPException(404, "There is no such mission.")
            found = mission(db, room, int(revision))
            return found if coordinator else {**found, "usage": None}

    @router.get("/missions/{revision}/replay")
    def replayed(
        revision: str,
        authorization: str = Header(),
        after: int = Query(default=0, ge=0, lt=2**63),
    ):
        """What happened, read from the records. Nothing is run or changed."""
        with access(authorization, "read") as (db, room, actor):
            coordinator = reader(db, room, actor)
            if not revision.isdecimal() or len(revision) > 9:
                raise HTTPException(404, "There is no such mission.")
            found = next(iter(missions(db, room, only=int(revision))), None)
            if not found:
                raise HTTPException(404, "There is no such mission.")
            told = replay.record(db, room, found["created"], found["until"], after)
            return {
                **told,
                "failures": replay.failures(told),
                # The records of the whole sandbox, so only for those who run it.
                "inconsistencies": replay.check(db, room) if coordinator else None,
            }

    @router.get("/agents/{agent}")
    def record_of(agent: str, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            coordinator = reader(db, room, actor)
            try:
                known = UUID(agent)
            except ValueError as error:
                raise HTTPException(404, "Agent unavailable.") from error
            if not db.execute(
                "select 1 from agents where room=%s and id=%s and (shared or owner=%s)",
                (room, known, actor),
            ).fetchone():
                raise HTTPException(404, "Agent unavailable.")
            found = performance(db, room, known)
            if not coordinator:
                for name in ("reported_usd", "estimated_usd", "unknown"):
                    found[name] = None
            return found

    return router
