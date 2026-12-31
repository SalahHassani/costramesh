"""Measured mission activity for coordinators. Counts and identifiers, never content."""

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from psycopg import sql

from agents.candidates import registry
from missions import orchestration
from security.access_control import protected

RANGES = {1: "hour", 7: "day", 30: "day"}
STEPS = """select s.run,s.step,s.state,s.started,r.task,r.agent,a.name,
    coalesce(nullif(s.route->>'runtime',''),'native') as runtime,s.receipt,s.charged,
    coalesce(u.input_tokens+u.output_tokens,0)::float8 as tokens,
    case when u.basis='reported' then u.amount_usd end as reported,
    case when u.basis='estimated' then u.amount_usd end as estimated,
    case when s.state='running' then clock_timestamp()
      else s.started+coalesce((s.receipt->>'elapsed_ms')::float8,
        (s.receipt->>'latency_ms')::float8,0)*interval '1 millisecond' end as ended
  from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
  join agents a on a.room=r.room and a.id=r.agent
  left join usage_records u on u.room=s.room and u.run=s.run and u.step=s.step
  where s.room=%(room)s and s.started>clock_timestamp()-%(days)s*interval '1 day'"""
ACTIVE = ("ready", "running", "waiting_for_tool")
WAITING = ("waiting_for_human", "verifying", "paused", "indeterminate")


def records(cursor) -> list[dict[str, Any]]:
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def workload(db, room):
    """What each agent holds now, whatever it runs on."""
    held = {
        row[0]: row[1:]
        for row in db.execute(
            """select agent,count(*) filter(where state in ('running','waiting_for_tool')),
              count(*) filter(where state='ready'),count(*) filter(where state=any(%s))
            from agent_runs where room=%s group by agent""",
            (list(WAITING), room),
        )
    }
    return [
        {
            "agent": item["agent"],
            "name": item["name"],
            "runtime": item["runtime"],
            "slots": item["slots"],
            **dict(
                zip(
                    ("running", "queued", "waiting"), held.get(item["agent"], (0, 0, 0))
                )
            ),
        }
        for item in registry(db, room)
    ]


def report(db, room, days):
    period = {"room": room, "days": days}
    unit = RANGES[days]
    outcomes = db.execute(
        """select a.id as agent,a.name,count(*) filter(where r.state='completed') as completed,
          count(*) filter(where r.state='failed') as failed
        from agent_runs r join agents a on a.room=r.room and a.id=r.agent
        where r.room=%(room)s and r.created>clock_timestamp()-%(days)s*interval '1 day'
          and r.state in ('completed','failed')
        group by a.id,a.name order by a.name,a.id""",
        period,
    )
    result = {
        "days": days,
        "unit": unit,
        "progress": orchestration.progress(db, room)["tasks"],
        "workload": workload(db, room),
        "outcomes": records(outcomes),
    }
    result["durations"] = records(
        db.execute(
            f"""select task,sum(extract(epoch from ended-started))::float8 as seconds,
              count(*) as attempts,max(started) as latest from ({STEPS}) steps
            group by task order by latest desc limit 12""",
            period,
        )
    )
    result["usage"] = records(
        db.execute(
            sql.SQL(
                """with steps as ({steps}),
                periods as (select generate_series(
                  date_trunc({unit},(clock_timestamp()-(%(days)s*interval '1 day')) at time zone 'utc'),
                  date_trunc({unit},clock_timestamp() at time zone 'utc'),
                  ('1 '||{unit})::interval) as period)
                select p.period at time zone 'utc' as period,
                  coalesce(sum(tokens) filter(where runtime='native'),0)::float8 as native,
                  coalesce(sum(tokens) filter(where runtime='claude-code'),0)::float8 as "claude-code",
                  coalesce(sum(tokens) filter(where runtime='codex'),0)::float8 as codex,
                  coalesce(sum(tokens) filter(where runtime not in ('native','claude-code','codex')),0)::float8 as other,
                  sum(reported)::float8 as cost,sum(estimated)::float8 as estimated
                from periods p left join (select date_trunc({unit},started at time zone 'utc') as period,
                    runtime,reported,estimated,tokens
                  from steps) s using(period) group by p.period order by p.period"""
            ).format(steps=sql.SQL(STEPS), unit=sql.Literal(unit)),
            period,
        )
    )
    result["unpriced_steps"] = db.execute(
        f"""select count(*) from ({STEPS}) steps where tokens>0
        and reported is null and estimated is null""",
        period,
    ).fetchone()[0]
    # Accepted results are progress. Finished tasks alone are only a claim.
    result["accepted"] = records(
        db.execute(
            """select p.period at time zone 'utc' as period,
              count(e.cursor) filter(where e.kind<>'mission.completed') as results,
              count(e.cursor) filter(where e.kind='mission.completed') as missions
            from (select generate_series(date_trunc(%(unit)s,
                (clock_timestamp()-%(days)s*interval '1 day') at time zone 'utc'),
              date_trunc(%(unit)s,clock_timestamp() at time zone 'utc'),
              ('1 '||%(unit)s)::interval) as period) p
            left join work_events e on e.room=%(room)s
              and date_trunc(%(unit)s,e.created at time zone 'utc')=p.period
              and (e.kind in ('mission.completed','task.accepted')
                or (e.kind='agent.run.decision' and e.payload->>'action'='accept'))
            group by p.period order by p.period""",
            {**period, "unit": unit},
        )
    )
    result["attempts"] = records(
        db.execute(
            f"""select agent,name,count(*) filter(where state='completed') as completed,
              count(*) filter(where state in ('failed','interrupted','indeterminate')) as lost
            from ({STEPS}) steps group by agent,name order by name,agent""",
            period,
        )
    )
    # Kinds of cost stay in their own columns, also when they belong to one mission.
    spent = """sum(u.amount_usd) filter(where u.basis='reported')::float8 as reported,
      sum(u.amount_usd) filter(where u.basis='estimated')::float8 as estimated,
      count(*) filter(where u.amount_usd is null) as unknown"""
    recent = """u.room=%(room)s and u.state<>'released'
      and u.created>clock_timestamp()-%(days)s*interval '1 day'"""
    result["cost_by_agent"] = records(
        db.execute(
            f"""select u.agent,coalesce(a.name,'Removed agent') as name,{spent}
            from usage_records u left join agents a on a.room=u.room and a.id=u.agent
            where {recent} group by u.agent,a.name order by name""",
            period,
        )
    )
    result["cost_by_mission"] = records(
        db.execute(
            f"""select v.revision,v.content->>'objective' as objective,{spent}
            from usage_records u join lateral (select revision,content
              from primary_mission_versions m where m.room=u.room and m.created<=u.created
              order by revision desc limit 1) v on true
            where {recent} group by v.revision,v.content order by v.revision desc limit 12""",
            period,
        )
    )
    result["memory"] = records(
        db.execute(
            """select m.author,coalesce(a.name,m.author) as name,
              count(*) filter(where m.state='verified') as verified,
              count(*) filter(where m.state in ('proposed','unverified')) as open,
              count(*) filter(where m.state in ('rejected','superseded','expired')) as replaced
            from shared_memory_now m
            left join agents a on a.room=m.room and m.author='agent:'||a.id
            where m.room=%(room)s and m.state<>'erased'
              and m.created>clock_timestamp()-%(days)s*interval '1 day'
            group by m.author,a.name order by name limit 30""",
            period,
        )
    )
    result["timeline"] = records(
        db.execute(
            f"""select run,step,state,task,agent,name,started,ended from ({STEPS}) steps
            order by started desc limit 200""",
            period,
        )
    )
    return result


def routes(access):
    router = APIRouter(prefix="/analytics")

    @router.get("")
    def summary(authorization: str = Header(), days: int = 7):
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            if days not in RANGES:
                raise HTTPException(422, "Choose 1, 7 or 30 days.")
            return report(db, room, days)

    return router
