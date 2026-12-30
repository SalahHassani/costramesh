"""Whose work may run on a computer without a container.

A task that another member of the sandbox wrote, started or answered reaches the tool on
the agent owner's computer. It runs only where a container holds it, unless the owner
names that person. The names are looked up when the work is taken, so a withdrawal counts
at once.
"""

SCHEMA = """
create table worker_trust(
 room bigint not null, agent uuid not null, member text not null, granted_by text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,agent,member),
 foreign key(room,agent) references agents(room,id) on delete cascade,
 foreign key(room,member) references assignments(room,name) on delete cascade);
"""


def people(db, room, run, task, actor, agent):
    """Every member whose words are in this run, also through the agents they own."""
    seen: set[object] = set()
    names, waiting = set(), [(run, task, actor, agent)]
    while waiting:
        run, task, actor, agent = waiting.pop()
        if run in seen:
            continue
        seen.add(run)
        names.add(actor)
        names.update(
            row[0]
            for row in db.execute(
                """select actor from work_events where room=%s and task=%s
                and (kind in ('task.created','task.edited','task.answered',
                    'workspace.request_changes','workspace.rebase','workspace.merge')
                  or (kind='agent.run.decision'
                    and payload->>'action' in ('answer','revise','retry','resume')))
                union (select actor from work_events where room=%s
                  and kind='agent.role_changed' and payload->>'agent'=%s
                  order by cursor desc limit 1)
                union select i->'from'->>'name' from agent_runs r,
                  jsonb_array_elements(coalesce(r.checkpoint->'inbox','[]')) i
                  where r.room=%s and r.id=%s and i->'from'->>'type'='coordinator'
                union select v.actor from primary_missions m
                  join primary_mission_versions v using(room,revision) where m.room=%s""",
                (room, task, room, str(agent), room, run, room),
            ).fetchall()
        )
        waiting += db.execute(
            """select p.id,p.task,p.actor,p.agent from delegated_tasks t
              join agent_delegations d on d.room=t.room and d.id=t.delegation
              join agent_runs p on p.room=d.room and p.id=d.run
              where t.room=%s and t.task=%s
            union select p.id,p.task,p.actor,p.agent from agent_reviews v
              join agent_runs p on p.room=v.room and p.id=v.subject_run
              where v.room=%s and v.task=%s
            union select p.id,p.task,p.actor,p.agent from agent_questions q
              join agent_runs p on p.room=q.room and p.id=q.run
              where q.room=%s and q.task=%s""",
            (room, task, room, task, room, task),
        ).fetchall()
    return [
        row[0]
        for row in db.execute(
            """select distinct p.name from unnest(%s::text[]) as n(name)
            left join agents a on a.room=%s and 'agent:'||a.id=n.name
            join assignments p on p.room=%s and p.human
              and p.name=coalesce(a.owner,n.name) order by p.name""",
            (list(names), room, room),
        ).fetchall()
    ]


def origins(db, room, run):
    """The members other than the agent's owner who this run comes from."""
    row = db.execute(
        """select r.task,r.actor,r.agent,a.owner from agent_runs r
        join agents a on a.room=r.room and a.id=r.agent where r.room=%s and r.id=%s""",
        (room, run),
    ).fetchone()
    if not row:
        return []
    return [name for name in people(db, room, run, *row[:3]) if name != row[3]]


def blocked(db, room, run):
    """Those of them whom the owner has not allowed to do without a container."""
    found = origins(db, room, run)
    if not found:
        return []
    allowed = {
        row[0]
        for row in db.execute(
            """select t.member from worker_trust t
            join agent_runs r on r.room=t.room and r.agent=t.agent
            join agents a on a.room=t.room and a.id=t.agent and a.owner=t.granted_by
            where r.room=%s and r.id=%s""",
            (room, run),
        ).fetchall()
    }
    return [name for name in found if name not in allowed]


def strangers(db, room, agent):
    """Members whose messages wait while this agent works without a container."""
    return [
        row[0]
        for row in db.execute(
            """select p.name from assignments p join agents a on a.room=p.room and a.id=%s
            where p.room=%s and p.name<>a.owner and not exists(select 1 from worker_trust t
              where t.room=p.room and t.agent=a.id and t.member=p.name
                and t.granted_by=a.owner)""",
            (agent, room),
        ).fetchall()
    ]


def allowed(db, room, agent):
    return [
        row[0]
        for row in db.execute(
            "select member from worker_trust where room=%s and agent=%s order by member",
            (room, agent),
        ).fetchall()
    ]


def allow(db, room, agent, member, owner):
    if (
        member == owner
        or not db.execute(
            "select 1 from assignments where room=%s and name=%s and human",
            (room, member),
        ).fetchone()
    ):
        return False
    db.execute(
        """insert into worker_trust(room,agent,member,granted_by) values(%s,%s,%s,%s)
        on conflict(room,agent,member) do update set granted_by=excluded.granted_by""",
        (room, agent, member, owner),
    )
    return True


def withdraw(db, room, agent, member):
    return bool(
        db.execute(
            "delete from worker_trust where room=%s and agent=%s and member=%s returning 1",
            (room, agent, member),
        ).fetchone()
    )
