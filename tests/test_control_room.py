"""The pages that answer: what is going on, and what waits for a person?"""

from datetime import timedelta

import office_team as team
import pytest
import test_tool_runtime as tools
from gateway_worker import WORK, archive, connect, credential
from test_agent_runtime import wait_state
from test_gateway import expire
from test_membership import apply, create, key_join
from test_workspaces import FILES, IMAGE

import server
from missions import control_room, workspaces


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        team.mission(client, headers, constraints="Use no paid service")
        yield client, headers, room


def get(desk, path):
    found = desk[0].get("/office" + path, headers=desk[1])
    return found.raise_for_status().json()


def waiting(desk, kind=None):
    found = get(desk, "/approvals")
    return [item for item in found if kind in (None, item["kind"])]


def test_every_kind_of_decision_says_what_each_answer_does():
    for label, yes, no in control_room.KINDS.values():
        assert label and yes.endswith(".") and no.endswith(".")


def test_the_first_page_follows_a_mission_from_start_to_acceptance(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder")
    page = get(desk, "/overview")
    assert page["mission"]["objective"] == "Prepare the notes"
    assert page["status"]["missions"] == 1 and page["status"]["tasks"] == 0
    # A key exists but nobody uses it. That is not the same as being available.
    assert page["agents"][0]["state"] == "disconnected"
    worker.register().raise_for_status()
    team.task(client, headers, "one", aid)
    team.task(client, headers, "two", aid, depends_on=["one"])
    page = get(desk, "/overview")
    assert (page["status"]["available"], page["agents"][0]["state"]) == (1, "available")
    second = page["tasks"][1]
    assert second["blocker"] == "Waits for one" and second["missing"] == ["one"]

    rid = team.start(client, headers, "one", allow_provider=True)
    job = worker.claim()
    page = get(desk, "/overview")
    assert page["status"]["running"] == 1 and page["status"]["busy"] == 1
    assert page["agents"][0]["tasks"] == ["one"]
    made = worker.upload(job, "notes.md", b"# Notes").raise_for_status().json()
    worker.finish(job, summary="Wrote the notes").raise_for_status()

    [item] = waiting(desk)
    assert (item["kind"], item["who"], item["why"]) == (
        "result",
        "Builder",
        "Wrote the notes",
    )
    assert item["resources"] == ["notes.md"] and item["run"] == rid
    assert item["yes"] and item["no"]
    team.control(client, headers, rid, "accept").raise_for_status()
    assert not waiting(desk)

    rid = team.start(client, headers, "two", allow_provider=True)
    worker.finish(worker.claim()).raise_for_status()
    team.control(client, headers, rid, "accept").raise_for_status()
    [item] = waiting(desk)
    assert item["kind"] == "mission" and "All 2 results" in item["why"]
    client.post(
        "/operations/accept", headers=headers, json={"revision": item["version"]}
    ).raise_for_status()
    page = get(desk, "/overview")
    assert page["status"]["missions"] == 0 and page["mission"]["accepted_by"] == "Owner"
    assert not page["approvals"]
    past = page["history"]
    assert past["missions"][0]["objective"] == "Prepare the notes"
    assert [item["key"] for item in past["results"]] == ["two", "one"]
    assert past["contributions"][0]["accepted"] == 2
    assert page["events"]

    # The tabs of the mission, and what a second objective changes.
    whole = get(desk, "/missions/1")
    assert whole["state"] == "completed" and whole["accepted"]["by"] == "Owner"
    assert whole["constraints"] == "Use no paid service"
    [file] = whole["files"]
    assert file["file"] == made["file"] and file["task"] == "one"
    assert whole["agents"][0]["completed"] == 2
    assert [line["task"] for line in whole["usage"]] == ["one", "two"]
    client.put(
        "/plan/mission", headers=headers, json={"revision": 1, "objective": "Next"}
    ).raise_for_status()
    team.task(client, headers, "three")
    assert [item["state"] for item in get(desk, "/missions")] == ["active", "completed"]
    assert {task["key"] for task in get(desk, "/missions/1")["tasks"]} == {"one", "two"}
    assert not get(desk, "/missions/2")["usage"]
    for wrong in ("9", "x", "-1", "9" * 30):
        reply = client.get(f"/office/missions/{wrong}", headers=headers)
        assert reply.status_code == 404


def test_the_monitor_shows_work_lost_work_and_the_isolation_of_workers(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder")
    worker.register().raise_for_status()
    for key in ("one", "two"):
        team.task(client, headers, key, aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    team.start(client, headers, "two", allow_provider=True)
    worker.claim()
    page = get(desk, "/monitor")
    [seen] = page["workers"]["agents"]
    assert seen["online"] and seen["running"] == 1 and seen["isolation"] == "unknown"
    [now] = page["running"]
    assert (now["run"], now["attempt"], now["overdue"]) == (rid, 1, False)
    assert [item["task"] for item in page["queued"]] == ["two"]
    assert page["tasks"] == {"running": 1, "waiting": 1}
    expire(rid)
    assert get(desk, "/monitor")["running"][0]["overdue"]
    wait_state(client, headers, rid, "ready")
    page = get(desk, "/monitor")
    assert not page["running"] and page["failed"][0]["task"] == "one"
    assert page["failed"][0]["reason"] and page["today"]["attempts"] == 1
    # Workers say "container" themselves, so only what they said is shown.
    assert "token" not in str(page["workers"]) and "digest" not in str(page["workers"])


def test_tools_questions_and_unknown_cost_wait_in_one_place(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    ben = team.agent(client, headers, "Ben")
    team.task(client, headers, "write", ada)
    team.task(client, headers, "ask", ben)
    tools.grant(client, headers, "file.write", ada).raise_for_status()
    team.script(
        monkeypatch,
        {
            "Ada": [tools.call("file.write", name="b.txt", text="new"), team.submit()],
            "Ben": [{"action": "question", "question": "Which port?"}],
        },
    )
    one = team.start(client, headers, "write", connected_tools=["file.write"])
    two = team.start(client, headers, "ask")
    wait_state(client, headers, one, "waiting_for_tool")
    wait_state(client, headers, two, "waiting_for_human")
    question, tool = waiting(desk)
    assert question["kind"] == "question" and "Which port?" in question["why"]
    assert tool["kind"] == "tool" and tool["input"] == {"name": "b.txt", "text": "new"}
    assert tool["resources"] == ["file.write", "Task write"]
    body = {"action": "reject_tool", "version": tool["version"]}
    client.post(
        f"/runtime/runs/{tool['run']}/control", headers=headers, json=body
    ).raise_for_status()
    wait_state(client, headers, one, "verifying")
    assert [item["kind"] for item in waiting(desk)] == ["question", "result"]

    client.put(
        "/usage/policy", headers=headers, json={"unknown_cost": "approve"}
    ).raise_for_status()
    aid, worker = connect(client, headers, "Remote")
    worker.register().raise_for_status()
    team.task(client, headers, "costly", aid)
    team.start(client, headers, "costly", allow_provider=True)
    assert worker.claim() is None
    [cost] = waiting(desk, "cost")
    assert cost["who"] == "Remote" and "cost" in cost["why"]


def test_connections_members_and_memory_wait_too(desk):
    client, headers, room = desk
    aid, worker = connect(client, headers, "Builder")
    assert not waiting(desk, "connection")
    keys = client.get("/gateway", headers=headers).json()[0]["credentials"]
    client.delete(
        f"/gateway/agents/{aid}/credentials/{keys[0]['id']}", headers=headers
    ).raise_for_status()
    team.task(client, headers, "one", aid)
    [item] = waiting(desk, "connection")
    assert item["security"] and "withdrawn" in item["why"] and "1 open" in item["why"]
    assert get(desk, "/overview")["agents"][0]["state"] == "revoked"
    credential(client, headers, aid)
    assert not waiting(desk, "connection")

    apply(client, room, "Mia")
    [item] = waiting(desk, "member")
    assert item["who"] == "Mia" and item["security"]

    body = {"category": "fact", "content": "The port is 80."}
    first = client.post(
        "/shared-memory", headers=headers, json={"title": "Port", **body}
    ).json()
    aid, worker = connect(
        client, headers, "Writer", [*WORK, "memory.recall", "memory.keep"]
    )
    worker.register().raise_for_status()
    team.task(client, headers, "two", aid)
    team.start(client, headers, "two", allow_provider=True)
    fix = {
        "category": "fact",
        "title": "Port",
        "content": "The port is 8080.",
        "relation": "corrects",
        "target": first["id"],
    }
    worker.finish(worker.claim(), share=[fix]).raise_for_status()
    [item] = waiting(desk, "correction")
    assert item["who"] == "Writer" and item["resources"][1] == "Changes M-1"


def test_code_waits_only_when_its_agent_is_done(desk, monkeypatch):
    client, headers, _ = desk
    monkeypatch.setattr(workspaces, "container", lambda profile: ("docker", IMAGE))
    aid, worker = connect(client, headers, "Builder")
    worker.register().raise_for_status()
    team.task(client, headers, "fix", aid)
    project = client.post(
        "/projects?name=calc",
        headers=headers,
        content=archive(**{name: data for name, data in FILES.items()}),
    ).json()["id"]
    client.post(
        f"/projects/{project}/workspaces",
        headers=headers,
        json={"task": "fix", "agent": aid, "profile": "python"},
    ).raise_for_status()
    team.start(client, headers, "fix", allow_provider=True)
    job = worker.claim()
    worker.on(
        job,
        "workspace",
        "PUT",
        content=archive(**{**FILES, "new.py": b"x=1\n"}),
        headers={"X-Base": "0"},
    ).raise_for_status()
    assert not waiting(desk, "code")
    worker.finish(job).raise_for_status()
    [item] = waiting(desk, "code")
    assert item["title"] == "calc, revision 1" and item["task"] == "fix"
    assert item["resources"][0] == "Not tested yet"
    assert get(desk, "/missions/1")["code"][0]["project"] == "calc"


def test_an_agent_has_a_record_of_its_work(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder")
    empty = get(desk, f"/agents/{aid}")
    assert empty["success"] is None and empty["attempts"] == 0
    worker.register().raise_for_status()
    for key in ("one", "two"):
        team.task(client, headers, key, aid)
        rid = team.start(client, headers, key, allow_provider=True)
        worker.finish(worker.claim()).raise_for_status()
    team.control(client, headers, rid, "accept").raise_for_status()
    found = get(desk, f"/agents/{aid}")
    assert (found["accepted"], found["open"], found["success"]) == (1, 1, 1)
    assert found["tokens"] == 2560 and found["reported_usd"] is None
    assert [item["task"] for item in found["tasks"]] == ["two", "one"]
    assert found["events"]
    assert client.get("/office/agents/x", headers=headers).status_code == 404


def test_money_and_security_are_for_coordinators_and_agents_see_nothing(desk):
    client, headers, room = desk
    aid, worker = connect(client, headers, "Builder")
    worker.register().raise_for_status()
    team.task(client, headers, "one", aid)
    client.post(
        "/agents",
        headers=headers,
        json={"name": "Diary", "provider": "external", "shared": False},
    ).raise_for_status()
    client.get("/room-state", headers={"Authorization": "Bearer wrong"})
    asked = apply(client, room, "Mia")
    client.post(
        f"/membership/requests/{asked['id']}",
        headers=headers,
        json={"action": "approve", "role": "worker"},
    ).raise_for_status()
    apply(client, room, "Nora")
    client.put(
        "/usage/limits",
        headers=headers,
        json={"scope": "mission", "tokens": 100, "warn_percent": 50},
    ).raise_for_status()
    team.start(client, headers, "one", allow_provider=True)
    job = worker.claim()
    assert not job or worker.finish(job).raise_for_status()
    with client.websocket_connect("/stream") as ws:
        mia = key_join(ws, room, "Mia", asked["api_key"], True)[0]
        page = client.get("/office/overview", headers=mia).raise_for_status().json()
        assert page["budget"] is None and page["security"] == []
        # An agent that its owner did not share is nobody else's business.
        assert [agent["name"] for agent in page["agents"]] == ["Builder"]
        names = [agent["name"] for agent in get(desk, "/overview")["agents"]]
        assert names == ["Builder", "Diary"]
        assert "member" not in {item["kind"] for item in page["approvals"]}
        assert client.get("/office/monitor", headers=mia).status_code == 403
        # The refusal is a security event, and the coordinator sees it.
        own = get(desk, "/overview")
        assert own["security"][0]["actor"] == "Mia"
        assert own["budget"]["token_limit"]
        assert client.get("/office/missions/1", headers=mia).json()["usage"] is None
    outside = {"Authorization": f"Bearer {worker.token}"}
    for path in ("overview", "approvals", "monitor", "missions", f"agents/{aid}"):
        reply = client.get("/office/" + path, headers=outside)
        assert reply.status_code in (401, 403)


def test_the_charts_count_what_people_accepted(desk):
    client, headers, _ = desk
    aid, worker = connect(client, headers, "Builder")
    worker.register().raise_for_status()
    team.task(client, headers, "one", aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    worker.claim()
    expire(rid)
    wait_state(client, headers, rid, "ready")
    worker.finish(worker.claim()).raise_for_status()
    team.control(client, headers, rid, "accept").raise_for_status()
    note = {"category": "fact", "title": "Port", "content": "It is 80."}
    client.post("/shared-memory", headers=headers, json=note).raise_for_status()
    data = client.get("/analytics?days=7", headers=headers).raise_for_status().json()
    assert sum(item["results"] for item in data["accepted"]) == 1
    assert len(data["accepted"]) == len(data["usage"])
    [tries] = data["attempts"]
    assert (tries["completed"], tries["lost"]) == (1, 1)
    [cost] = data["cost_by_mission"]
    assert cost["revision"] == 1 and cost["reported"] is None and cost["unknown"] >= 1
    assert data["cost_by_agent"][0]["name"] == "Builder"
    assert data["memory"][0]["open"] + data["memory"][0]["verified"] >= 1


def test_the_first_page_stays_quick_with_many_agents_and_events(desk):
    client, headers, _ = desk
    for place in range(25):
        team.agent(client, headers, f"Agent {place}")
    with server.store.connect() as db:
        [(room,)] = db.execute("select id from rooms").fetchall()
        db.execute(
            """insert into work_tasks(room,key,owner,body)
            select %s,'task'||n,'Owner',jsonb_build_object('title','T','criteria','C',
              'instructions','I','depends_on','[]'::jsonb,'priority',0)
            from generate_series(0,99) n""",
            (room,),
        )
        db.execute(
            """insert into work_events(room,task,actor,kind,payload)
            select %s,'task'||n%%25,'Owner','task.edited','{}' from generate_series(1,5000) n""",
            (room,),
        )
    answer = client.get("/office/overview", headers=headers).raise_for_status()
    assert answer.elapsed < timedelta(seconds=2)
    assert len(answer.json()["agents"]) == 25
