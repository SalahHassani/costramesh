"""Which agents may take a task, in the order in which to ask them."""

from agents import agent_runs, capabilities, scheduling
from missions import planning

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
