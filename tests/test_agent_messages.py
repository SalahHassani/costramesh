"""Addressed messages between agents and people, and their delivery during runs."""

import json
from threading import Event
from uuid import UUID

import office_team as team
import pytest
from fastapi.testclient import TestClient
from office_team import submit
from test_agent_runtime import wait_state
from test_membership import apply, create, key_join

import agent_messages
import schema
import server
import worker_runtime


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        team.mission(client, headers)
        yield client, headers, room


def post(client, headers, **body):
    return client.post("/runtime/messages", headers=headers, json=body)


def test_send_is_idempotent_and_records_recipients(desk):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    body = {"key": "one", "text": "Use the new API marker", "to": [ada]}
    first = post(client, headers, **body)
    assert first.status_code == 201
    assert post(client, headers, **body).json() == first.json()
    assert post(client, headers, **{**body, "text": "Other"}).status_code == 409
    post(client, headers, key="two", text="Later", to=[ada])
    listed = client.get("/runtime/messages?newest=true&limit=1", headers=headers).json()
    assert [item["text"] for item in listed] == ["Later"]
    message = client.get("/runtime/messages", headers=headers).json()[0]
    assert message["author"] == {"type": "person", "name": "Owner"}
    assert [(row["name"], row["state"]) for row in message["recipients"]] == [
        ("Ada", "pending")
    ]
    event = team.events(client, headers, "agent.message.sent")[0]
    assert event["payload"]["recipients"] == [ada]
    assert "marker" not in json.dumps(event)
    assert client.get("/runtime/runs", headers=headers).json() == []


def test_audiences_resolve_to_current_team(desk):
    client, headers, _ = desk
    ids = {
        name: team.agent(client, headers, name)
        for name in ("Role", "Task", "Idle", "Done")
    }
    muted = team.agent(client, headers, "Muted", ["task.execute"])
    client.put(
        f"/plan/roles/{ids['Role']}", headers=headers, json={"role": "Researcher"}
    ).raise_for_status()
    team.task(client, headers, "open", ids["Task"])
    team.task(client, headers, "muted", muted)

    def reach(**body):
        response = post(client, headers, text="Hello", **body)
        return (
            set(response.json()["recipients"])
            if response.status_code == 201
            else response.status_code
        )

    assert reach(key="all", audience="mission") == {ids["Role"], ids["Task"]}
    assert reach(key="role", audience="role", target="researcher") == {ids["Role"]}
    assert reach(key="task", audience="task", target="open") == {ids["Task"]}
    assert reach(key="none", audience="task", target="muted") == 422
    assert reach(key="lead", audience="coordinator") == set()
    assert reach(key="muted", to=[muted]) == 422
    assert reach(key="both", to=[ids["Idle"], muted]) == 422
    assert reach(key="empty") == 422
    assert reach(key="mixed", audience="mission", to=[ids["Idle"]]) == 422
    with server.store.connect() as db:
        body = agent_messages.Outgoing(text="Hi", audience="mission")
        room = db.execute("select id from rooms").fetchone()[0]
        assert agent_messages.recipients(db, room, body, UUID(ids["Role"])) == [
            UUID(ids["Task"])
        ]


def test_two_agents_exchange_messages(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    ben = team.agent(client, headers, "Ben")
    team.task(client, headers, "research", ada)
    team.task(client, headers, "build", ben)

    def tell(context):
        assert {mate["name"] for mate in context["teammates"]} == {"Ben"}
        return {
            "action": "message",
            "to": [ben],
            "kind": "finding",
            "text": "The API uses transactions.",
            "evidence": [context["shared_evidence"][0]["id"]],
        }

    def answer(context):
        [message] = context["messages"]
        assert message["from"] == {"type": "agent", "id": ada, "name": "Ada"}
        assert message["task"] == "research"
        assert context["shared_evidence"][0]["content"] == "Transactions are used."
        return {
            "action": "message",
            "to": [ada],
            "reply_to": message["cursor"],
            "text": "Understood.",
        }

    seen = team.script(
        monkeypatch,
        {
            "Ada": [
                {
                    "action": "finding",
                    "title": "do work",
                    "content": "Transactions are used.",
                },
                tell,
                submit(),
            ],
            "Ben": [answer, submit()],
        },
    )
    first = team.start(client, headers, "research", publish_findings=True)
    wait_state(client, headers, first, "verifying")
    second = team.start(client, headers, "build")
    run = wait_state(client, headers, second, "verifying")
    sent, reply = client.get("/runtime/messages", headers=headers).json()
    assert sent["author"]["name"] == "Ada" and sent["run"] == first
    assert sent["evidence"][0]["version"] == 1
    assert reply["correlation"] == sent["correlation"]
    assert sent["recipients"][0]["state"] == "delivered"
    assert run["checkpoint"]["journal"][-1]["kind"] == "message_sent"
    assert len(seen["Ben"]) == 2


def test_rejected_message_does_not_stop_the_run(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    stranger = "00000000-0000-4000-8000-000000000000"
    seen = team.script(
        monkeypatch,
        {
            "Ada": [
                {"action": "message", "to": [stranger], "text": "Hi"},
                {"action": "message", "to": [ada], "text": "Myself"},
                {"action": "message", "audience": "task", "text": "No target"},
                submit(),
            ]
        },
    )
    run = wait_state(client, headers, team.start(client, headers, "notes"), "verifying")
    assert [item["kind"] for item in run["checkpoint"]["journal"]] == [
        "message_rejected"
    ] * 3
    assert len(seen["Ada"]) == 4
    assert client.get("/runtime/messages", headers=headers).json() == []


def test_run_message_limit(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    tell = {"action": "message", "audience": "coordinator", "text": "Update"}
    team.script(monkeypatch, {"Ada": [tell] * 7 + [submit()]})
    rid = team.start(client, headers, "notes", max_steps=9)
    run = wait_state(client, headers, rid, "verifying")
    assert run["checkpoint"]["journal"][-1]["kind"] == "message_rejected"
    assert len(client.get("/runtime/messages", headers=headers).json()) == 6


def test_message_permission_is_required_on_both_sides(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada", ["task.execute"])
    team.task(client, headers, "notes", ada)
    seen = team.script(
        monkeypatch,
        {
            "Ada": [
                {"action": "message", "audience": "coordinator", "text": "Hi"},
                submit(),
            ]
        },
    )
    run = wait_state(client, headers, team.start(client, headers, "notes"), "verifying")
    assert run["checkpoint"]["journal"][0]["kind"] == "message_rejected"
    assert seen["Ada"][0]["teammates"] == []


def test_coordinator_steers_an_active_run(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    entered, release = Event(), Event()

    def held(context):
        entered.set()
        assert release.wait(8)
        return {"action": "progress", "note": "Started"}

    seen = team.script(monkeypatch, {"Ada": [held, submit()]})
    rid = team.start(client, headers, "notes")
    assert entered.wait(8)
    post(
        client,
        headers,
        key="steer",
        kind="instruction",
        audience="task",
        target="notes",
        text="Write for contributors.",
    ).raise_for_status()
    release.set()
    wait_state(client, headers, rid, "verifying")
    [message] = seen["Ada"][1]["messages"]
    assert message["from"] == {"type": "coordinator", "name": "Owner"}
    assert message["kind"] == "instruction"
    kinds = {
        event["kind"] for event in client.get("/plan/events", headers=headers).json()
    }
    assert "agent.run.paused" not in kinds


def test_withheld_when_the_author_loses_authority(desk, monkeypatch):
    client, headers, _ = desk
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    post(client, headers, key="one", to=[ada], text="Old order").raise_for_status()
    with server.store.connect() as db:
        db.execute(
            """insert into assignments(room,name,human,role,powers,capabilities)
            select room,'Former',true,'coordinator',powers,'{}' from assignments"""
        )
        db.execute("update conversation_messages set author='Former'")
    seen = team.script(monkeypatch, {"Ada": [submit()]})
    wait_state(client, headers, team.start(client, headers, "notes"), "verifying")
    assert seen["Ada"][0]["messages"] == []
    [message] = client.get("/runtime/messages", headers=headers).json()
    assert message["recipients"][0]["state"] == "withheld"


def test_messages_respect_sandbox_role_and_privacy(desk, monkeypatch):
    client, headers, room = desk
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    private = (
        client.post("/conversations", headers=headers, json={"title": "Private"})
        .raise_for_status()
        .json()["id"]
    )
    client.post(
        f"/conversations/{private}/messages",
        headers=headers,
        json={"key": "1", "text": "PRIVATE-MARKER"},
    ).raise_for_status()
    post(client, headers, key="one", to=[ada], text="Public note").raise_for_status()
    member, other = apply(client, room, "Member"), create(client, "Other")
    client.post(
        f"/membership/requests/{member['id']}",
        headers=headers,
        json={"action": "approve"},
    ).raise_for_status()
    seen = team.script(monkeypatch, {"Ada": [submit()]})
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
    ):
        worker, _ = key_join(a, room, "Member", member["api_key"], True)
        outsider, _ = key_join(b, other, "Other", other["api_key"], True)
        assert post(client, worker, key="x", to=[ada], text="Hi").status_code == 403
        assert len(client.get("/runtime/messages", headers=worker).json()) == 1
        assert post(client, outsider, key="x", to=[ada], text="Hi").status_code == 422
        assert client.get("/runtime/messages", headers=outsider).json() == []
    [channel] = [
        thread
        for thread in client.get("/conversations", headers=headers).json()
        if thread["title"] == "Mission channel"
    ]
    assert (
        client.post(
            f"/conversations/{channel['id']}/messages",
            headers=headers,
            json={"key": "2", "text": "Unaddressed"},
        ).status_code
        == 409
    )
    wait_state(client, headers, team.start(client, headers, "notes"), "verifying")
    exposed = [
        seen["Ada"],
        client.get("/runtime/messages", headers=headers).json(),
        client.get("/plan/events", headers=headers).json(),
    ]
    assert "PRIVATE-MARKER" not in json.dumps(exposed)


def test_external_worker_uses_the_same_channel(desk):
    client, headers, room = desk
    ada = team.agent(client, headers, "Ada")
    robot = team.agent(client, headers, "Robot", provider="external")
    auth = {**headers, "X-Owner": room["owner"]}
    key = client.post("/keys", headers=auth, json={"name": "bot"}).json()["api_key"]
    with client.websocket_connect("/stream") as ws:
        worker, _ = key_join(ws, room, "bot", key, False)
        path = "/runtime/worker/messages"
        hello = {"key": "1", "to": [ada], "text": "Hello"}
        assert client.post(path, headers=worker, json=hello).status_code == 403
        client.put(
            f"/agents/{robot}/worker",
            headers={**headers, "X-Worker-Key": key},
            json={"name": "bot"},
        ).raise_for_status()
        assert client.post(path, headers=worker, json=hello).status_code == 201
        assert client.get("/runtime/messages", headers=worker).status_code == 403
        post(client, headers, key="2", to=[robot], text="Hello bot").raise_for_status()

        def receive(*cursors):
            return (
                client.post(
                    path + "/receive",
                    headers=worker,
                    json={"acknowledge": list(cursors)},
                )
                .raise_for_status()
                .json()
            )

        [message] = receive()
        assert receive() == [message]
        assert receive(message["cursor"]) == []


def test_delivered_message_survives_worker_interruption(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    runner = worker_runtime.run

    async def paused(store, policy, stop):
        await stop.wait()

    monkeypatch.setattr(worker_runtime, "run", paused)
    from agent_runtime import ModelStep, claim

    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        room = create(client)
        headers = team.owner(ws, room)
        team.mission(client, headers)
        ada = team.agent(client, headers, "Ada")
        team.task(client, headers, "notes", ada)
        post(client, headers, key="1", to=[ada], text="Remember").raise_for_status()
        rid = team.start(client, headers, "notes")
        assert isinstance(claim(server.store, server.policy), ModelStep)
        with server.store.connect() as db:
            db.execute("update agent_runs set deadline=now()")
    monkeypatch.setattr(worker_runtime, "run", runner)
    seen = team.script(monkeypatch, {"Ada": [submit()]})
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        wait_state(client, headers, rid, "verifying")
        assert [item["text"] for item in seen["Ada"][0]["messages"]] == ["Remember"]
        [message] = client.get("/runtime/messages", headers=headers).json()
        assert [row["state"] for row in message["recipients"]] == ["delivered"]


def test_revision_15_upgrade_keeps_conversations(desk):
    client, headers, _ = desk
    thread = client.post(
        "/conversations", headers=headers, json={"title": "Before"}
    ).json()["id"]
    path = f"/conversations/{thread}/messages"
    client.post(
        path, headers=headers, json={"key": "1", "text": "Kept"}
    ).raise_for_status()
    before = client.get(path, headers=headers).json()
    with server.store.connect() as db:
        db.execute(
            """drop table message_recipients,message_envelopes,agent_reviews,delegated_tasks,
              agent_delegations cascade;
            alter table work_questions drop column agent,drop column run,drop column details;
            drop table registered_tools,tool_grants,tool_executions,workspace_checks,
              workspace_revisions,workspaces,project_versions,projects,code_blobs cascade;
            drop table agent_questions,gateway_workers,gateway_credentials,gateway_requests,run_artifacts,
              storage_samples,usage_records,provider_statements,usage_limits;
            alter table agents drop column paused;
            alter table conversations drop column purpose;
            alter table primary_missions drop column halted,drop column accepted_revision,
              drop column accepted_by,drop column accepted_note;
            update mesh_schema set revision=15"""
        )
    server.store.setup(server.store.url)
    assert client.get(path, headers=headers).json() == before
    with server.store.connect() as db:
        assert db.execute("select purpose from conversations").fetchall() == [
            ("thread",)
        ]
        assert db.execute("select revision from mesh_schema").fetchone() == (
            schema.VERSION,
        )
