"""Choosing agents from measured runs: what counts, what does not, and who still may not."""

from uuid import uuid4

import pytest
from office_team import WORK, agent, mission, owner, task
from psycopg.types.json import Jsonb
from test_membership import create
from test_planning import spec

import server
from agents import scheduling


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        with server.store.connect() as db:
            number = db.execute("select room from primary_missions").fetchone()[0]
        yield client, headers, number


def past(room, aid, state="completed", *, seconds=60, cost=None, count=1, **values):
    """Runs as the runtime leaves them, with step receipts and usage records."""
    checkpoint = {"reviewer": "Owner"} if state == "completed" else {}
    checkpoint.update(values.get("checkpoint", {}))
    with server.store.connect() as db:
        for _ in range(count):
            rid, key = uuid4(), "past-" + uuid4().hex[:8]
            db.execute(
                "insert into work_tasks(room,key,body,status,owner) values(%s,%s,%s,%s,'Owner')",
                (
                    room,
                    key,
                    Jsonb(spec(key, capabilities=values.get("skills", []))),
                    "completed",
                ),
            )
            db.execute(
                """insert into agent_runs(room,id,task,agent,actor,nonce,actor_digest,
                  agent_revision,task_revision,state,settings,checkpoint,step_count,created)
                select room,%s,%s,id,'Owner',%s,'x',revision-%s,1,%s,'{}',%s,1,
                  clock_timestamp()-%s*interval '1 day' from agents where room=%s and id=%s""",
                (
                    rid,
                    key,
                    key,
                    values.get("older", 0),
                    state,
                    Jsonb(checkpoint),
                    values.get("days", 1),
                    room,
                    aid,
                ),
            )
            db.execute(
                """insert into agent_run_steps(room,run,step,state,route,reservation,receipt)
                values(%s,%s,1,'completed','{}',0,%s)""",
                (room, rid, Jsonb({"elapsed_ms": seconds * 1000})),
            )
            db.execute(
                """insert into usage_records(room,reference,run,step,agent,runtime,amount_usd,basis)
                values(%s,%s,%s,1,%s,'native',%s,%s)""",
                (room, key, rid, aid, cost, "unknown" if cost is None else "reported"),
            )


def order(desk, key="next", goal="balanced"):
    client, headers, _ = desk
    return (
        client.get(f"/runtime/tasks/{key}/candidates?goal={goal}", headers=headers)
        .raise_for_status()
        .json()
    )


def names(found):
    return [item["name"] for item in found]


def test_little_history_changes_nothing(desk):
    client, headers, room = desk
    a, b = (agent(client, headers, name) for name in ("Ann", "Bob"))
    task(client, headers, "next")
    before = names(order(desk))
    past(room, a, "failed", count=scheduling.ENOUGH - 1)
    past(room, b, "failed", count=scheduling.ENOUGH - 1)
    found = order(desk)
    assert names(found) == before
    assert {item["score"] for item in found} == {None}
    assert "too few to judge" in found[0]["reason"]
    assert found[0]["record"]["seconds"] is None


def test_each_goal_prefers_what_it_names(desk):
    client, headers, room = desk
    good, quick, cheap = (
        agent(client, headers, name) for name in ("Good", "Quick", "Cheap")
    )
    task(client, headers, "next")
    past(room, good, count=20, seconds=600, cost=1)
    past(room, quick, count=16, seconds=60, cost=1)
    past(room, quick, "failed", count=4, seconds=60, cost=1)
    past(room, cheap, count=16, seconds=600, cost=0.1)
    past(room, cheap, "failed", count=4, seconds=600, cost=0.1)
    assert names(order(desk, goal="quality"))[0] == "Good"
    assert names(order(desk, goal="fast"))[0] == "Quick"
    assert names(order(desk, goal="economy"))[0] == "Cheap"
    assert "16 of 20 runs accepted, about 1 min of work, about $1.00" in str(
        order(desk, goal="fast")[0]["reason"]
    )


def test_failures_cost_time_and_an_unproven_agent_gets_a_fair_place(desk):
    client, headers, room = desk
    solid, shaky, _new = (
        agent(client, headers, name) for name in ("Solid", "Shaky", "New")
    )
    task(client, headers, "next")
    past(room, solid, count=10)
    past(room, shaky, count=1)
    past(room, shaky, "failed", count=9, checkpoint={"lost": True})
    found = order(desk)
    assert names(found) == ["Solid", "New", "Shaky"]
    assert "worker lost 9 times" in found[2]["reason"]


def test_fitting_and_current_work_counts_more(desk):
    client, headers, room = desk
    values = {"capabilities": ["python", "docs"]}
    coder = agent(client, headers, "Coder", **values)
    writer = agent(client, headers, "Writer", **values)
    task(client, headers, "next", capabilities=["python"])
    for aid, strong, weak in ((coder, "python", "docs"), (writer, "docs", "python")):
        past(room, aid, count=8, skills=[strong])
        past(room, aid, "failed", count=8, skills=[weak])
    assert names(order(desk)) == ["Coder", "Writer"]
    changed = agent(client, headers, "Changed", **values)
    past(room, changed, count=8, skills=["python"], older=1)
    record = next(i for i in order(desk) if i["name"] == "Changed")["record"]
    assert record["runs"] == 8 and record["weight"] == 4 and not record["enough"]


def test_what_does_not_count(desk):
    client, headers, room = desk
    aid = agent(client, headers, "Ann")
    task(client, headers, "next")
    past(room, aid, "cancelled", count=9)
    past(room, aid, count=9, days=scheduling.DAYS + 5)
    past(room, aid, count=6, cost=1)
    past(room, aid, count=1, cost=None)
    (found,) = order(desk)
    assert found["record"]["runs"] == 7
    # One run hides its cost, so the agent's cost is unknown and not one dollar.
    assert found["record"]["cost_usd"] is None
    records = client.get("/runtime/records", headers=headers).json()
    assert records[aid]["runs"] == 7


def test_history_never_gives_a_right(desk):
    client, headers, room = desk
    star = agent(client, headers, "Star", ["conversation.reply"])
    plain = agent(client, headers, "Plain")
    task(client, headers, "next")
    past(room, star, count=20)
    past(room, plain, "failed", count=20)
    assert names(order(desk)) == ["Plain"]


def test_a_team_spreads_work_and_says_why(desk):
    client, headers, room = desk
    good, other = (agent(client, headers, name, WORK) for name in ("Good", "Other"))
    past(room, good, count=10)
    past(room, other, count=6)
    past(room, other, "failed", count=4)
    for key in ("one", "two"):
        task(client, headers, key)
    request = {"key": "t", "tasks": ["one", "two"], "agents": [good, other]}
    bad = client.post(
        "/runtime/team", headers=headers, json={**request, "goal": "luck"}
    )
    assert bad.status_code == 422
    client.post(
        "/runtime/team", headers=headers, json={**request, "goal": "quality"}
    ).raise_for_status()
    events = [
        event
        for event in client.get("/plan/events", headers=headers).json()
        if event["kind"] == "task.scheduled"
    ]
    # The better agent is taken after the first task, so the free one gets the second.
    assert [event["payload"]["agent"] for event in events] == [good, other]
    assert events[0]["payload"]["goal"] == "quality"
    assert "10 of 10 runs accepted" in events[0]["payload"]["reason"]
    assert len(events[0]["payload"]["considered"]) == 2


def test_a_worse_value_never_ranks_better():
    values = [None, 1, 2, 50]
    known = [scheduling.behind(value, 1) for value in values[1:]]
    assert known == sorted(known) and known[0] == 0
    assert scheduling.behind(None, 1) == 0.5
    assert scheduling.behind(0, 0) == 0
