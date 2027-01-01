"""What happened in one mission, read back from its records.

This is a reconstruction, not a second run. Nothing here calls a model or a tool, starts
work or writes: it reads what was stored when things happened. A mission cannot be run
again from it, because models answer differently and the world outside has moved on.
"""

from agents.agent_runs import TRANSITIONS

MOST = 2000
STATES = set(TRANSITIONS).union(*TRANSITIONS.values())


def names(cursor):
    return [column.name for column in cursor.description]


def rows(db, query, values):
    found = db.execute(query, values)
    return [dict(zip(names(found), row)) for row in found.fetchall()]


def moved(kind):
    """The state that an event says a run took, or nothing."""
    state = kind.removeprefix("agent.run.")
    return state if state != kind and state in STATES else ""


def record(db, room, start, until=None, after=0):
    """The events of one period in the order in which they were stored, with what each
    agent was given and what left the sandbox."""
    span = {"room": room, "from": start, "until": until, "after": after, "most": MOST}
    during = "created between %(from)s and coalesce(%(until)s::timestamptz,'infinity')"
    events = rows(
        db,
        f"""select cursor,created as at,actor,kind,task,payload from work_events
        where room=%(room)s and cursor>%(after)s and {during}
        order by cursor limit %(most)s""",
        span,
    )
    runs = rows(
        db,
        f"""select r.id::text as id,r.task,r.state,r.task_revision,r.agent_revision,
          coalesce(a.name,'Removed agent') as agent,r.checkpoint->>'reason' as reason
        from agent_runs r left join agents a on a.room=r.room and a.id=r.agent
        where r.room=%(room)s and r.{during} order by r.created,r.id limit %(most)s""",
        span,
    )
    attempts = rows(
        db,
        f"""select s.run::text as run,s.step as number,s.state,s.route->>'model' as model,
          coalesce(s.receipt->>'reason',s.receipt->>'error') as reason
        from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
        where s.room=%(room)s and r.{during} order by s.started,s.step limit %(most)s""",
        span,
    )
    for run in runs:
        run["attempts"] = [one for one in attempts if one["run"] == run["id"]]
    actions = rows(
        db,
        f"""select id::text as id,task,run::text as run,tool,input,input_digest,side_effect,
          state,verification,approver,error,created
        from tool_executions where room=%(room)s and {during} order by created,id
        limit %(most)s""",
        span,
    )
    return {
        "events": events,
        "runs": runs,
        "actions": actions,
        "more": len(events) == MOST,
    }


def check(db, room):
    """Where the records of a sandbox disagree with each other. Nothing is repaired."""
    found = []
    seen: dict[str, str] = {}
    for run, kind in db.execute(
        """select payload->>'run',kind from work_events where room=%s
        and kind like 'agent.run.%%' and payload ? 'run' order by cursor""",
        (room,),
    ):
        state = moved(kind)
        if not state:
            continue
        before = seen.get(run)
        if before and state != before and state not in TRANSITIONS.get(before, set()):
            found.append(f"Run {run} went from {before} to {state}.")
        seen[run] = state
    for run, state in db.execute(
        "select id::text,state from agent_runs where room=%s order by created", (room,)
    ):
        if run in seen and seen[run] != state:
            found.append(f"Run {run} is {state}, but its history ends at {seen[run]}.")
    for xid, state in db.execute(
        """select x.id::text,x.state from tool_executions x where x.room=%s
        and x.state in ('completed','failed','indeterminate') and not exists(
          select 1 from work_events e where e.room=x.room
            and e.kind in ('agent.tool.'||x.state,'agent.tool.checked')
            and e.payload->>'execution'=x.id::text)""",
        (room,),
    ):
        found.append(f"Action {xid} is {state}, but no event says so.")
    return found


def failures(found):
    """Why work of a record did not finish, in the words that were stored then."""
    why = []
    for run in found["runs"]:
        if run["state"] not in ("failed", "cancelled", "indeterminate", "paused"):
            continue
        reasons = [one["reason"] for one in run["attempts"] if one["reason"]]
        why.append(
            {
                "task": run["task"],
                "agent": run["agent"],
                "state": run["state"],
                "attempts": len(run["attempts"]),
                "reason": run["reason"]
                or (reasons[-1] if reasons else "No reason was stored."),
            }
        )
    for action in found["actions"]:
        if action["state"] in ("failed", "indeterminate"):
            why.append(
                {
                    "task": action["task"],
                    "agent": action["tool"],
                    "state": action["state"],
                    "attempts": 1,
                    "reason": action["error"] or "No reason was stored.",
                }
            )
    return why
