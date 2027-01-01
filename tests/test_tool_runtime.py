"""Registry, grants, exact approvals and durable receipts for connected tools."""

import office_team as team
import pytest
from office_team import submit
from test_agent_runtime import wait_state
from test_membership import create

import server
from agents import tool_runtime


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        team.mission(client, headers)
        ada = team.agent(client, headers, "Ada")
        team.task(client, headers, "notes", ada)
        client.post(
            "/files", headers={**headers, "X-Filename": "a.txt"}, content=b"alpha\nbeta"
        ).raise_for_status()
        yield client, headers, ada


def grant(client, headers, tool, agent, version="1", **values):
    return client.put(
        f"/tools/registry/{tool}/grants",
        headers=headers,
        json={"agent": agent, "version": version, **values},
    )


def call(tool, **arguments):
    return {"action": "call_tool", "tool": tool, "arguments": arguments}


def receipts(client, headers):
    return client.get("/tools/executions", headers=headers).raise_for_status().json()


def test_granted_tool_runs_with_a_receipt(desk, monkeypatch):
    client, headers, ada = desk
    body = {"key": "x", "task": "notes", "connected_tools": ["file.read"]}
    assert client.post("/runtime/runs", headers=headers, json=body).status_code == 403
    grant(client, headers, "file.read", ada).raise_for_status()
    seen = team.script(
        monkeypatch,
        {
            "Ada": [
                call("file.write", name="b", text="b"),
                call("file.read", name=4),
                call("file.read", name="missing"),
                call("file.read", name="a.txt"),
                submit(),
            ]
        },
    )
    rid = team.start(client, headers, "notes", connected_tools=["file.read"])
    run = wait_state(client, headers, rid, "verifying")
    kinds = [item["kind"] for item in run["checkpoint"]["journal"]]
    assert kinds == ["call_tool_rejected"] * 2 + ["tool_result"] * 2
    assert seen["Ada"][4]["recent_checkpoints"][-1]["result"]["text"] == "alpha\nbeta"
    assert [row["state"] for row in receipts(client, headers)] == [
        "completed",
        "failed",
    ]


def test_unusable_input_fails_without_blocking_the_queue(desk, monkeypatch):
    client, headers, ada = desk
    grant(client, headers, "file.read", ada).raise_for_status()
    team.script(
        monkeypatch,
        {
            "Ada": [
                call("file.read", name="a.txt", version=10**12),
                call("file.read", name="a.txt"),
                submit(),
            ]
        },
    )
    rid = team.start(client, headers, "notes", connected_tools=["file.read"])
    wait_state(client, headers, rid, "verifying")
    assert [row["state"] for row in receipts(client, headers)] == [
        "completed",
        "failed",
    ]


def test_unreadable_server_answer_leaves_the_outcome_unknown(desk, monkeypatch):
    client, headers, ada = desk
    grant(client, headers, "file.write", ada).raise_for_status()

    def broken(*_):
        raise ValueError("bad answer")

    monkeypatch.setattr(tool_runtime, "call_mcp", broken)
    job = tool_runtime.Job(1, ada, ada, "mcp.demo.send", "demo", "send", {}, ada)
    monkeypatch.setattr(tool_runtime, "claim", lambda *_: job)
    settled = []

    class Database:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, *_):
            return self

        def fetchone(self):
            return (True,)

    monkeypatch.setattr(tool_runtime, "settle", lambda *args: settled.append(args[3]))
    store = type("Store", (), {"connect": Database})()
    assert tool_runtime.dispatch(store, None) and settled == ["indeterminate"]


def test_side_effect_needs_exact_approval_and_is_not_repeated(desk, monkeypatch):
    client, headers, ada = desk
    grant(client, headers, "file.write", ada).raise_for_status()
    write = call("file.write", name="b.txt", text="new")
    team.script(monkeypatch, {"Ada": [write, write, submit()]})
    rid = team.start(client, headers, "notes", connected_tools=["file.write"])
    wait_state(client, headers, rid, "waiting_for_tool")
    assert receipts(client, headers)[0]["state"] == "awaiting_approval"
    assert len(client.get("/files", headers=headers).json()) == 1
    team.control(client, headers, rid, "approve_tool").raise_for_status()
    run = wait_state(client, headers, rid, "verifying")
    [receipt] = receipts(client, headers)
    assert receipt["state"] == "completed" and receipt["approver"] == "Owner"
    assert receipt["verification"] == "confirmed"
    assert run["checkpoint"]["journal"][-1]["kind"] == "call_tool_rejected"
    assert len(client.get("/files", headers=headers).json()) == 2


def test_changed_input_or_revoked_grant_voids_approval(desk, monkeypatch):
    client, headers, ada = desk
    grant(client, headers, "file.write", ada).raise_for_status()
    team.script(
        monkeypatch, {"Ada": [call("file.write", name="b.txt", text="new"), submit()]}
    )
    rid = team.start(client, headers, "notes", connected_tools=["file.write"])
    wait_state(client, headers, rid, "waiting_for_tool")
    with server.store.connect() as db:
        db.execute(
            """update tool_executions set input='{"name":"b.txt","text":"other"}'"""
        )
    team.control(client, headers, rid, "approve_tool").raise_for_status()
    wait_state(client, headers, rid, "verifying")
    [receipt] = receipts(client, headers)
    assert receipt["state"] == "failed"
    assert receipt["error"] == "Tool authorization changed."
    assert len(client.get("/files", headers=headers).json()) == 1


def test_mcp_discovery_grants_nothing_and_changes_void_grants(desk, monkeypatch):
    client, headers, ada = desk
    from mcp.types import Tool

    monkeypatch.setenv("MESH_MCP_SERVERS", '{"demo":{"url":"http://127.0.0.1:9/mcp"}}')
    definition = {"type": "object", "properties": {"q": {"type": "string"}}}
    offered = [Tool(name="find", description="Find", inputSchema=definition)]
    monkeypatch.setattr(tool_runtime, "discover", lambda server: offered)
    monkeypatch.setattr(
        tool_runtime,
        "call_mcp",
        lambda server, name, args, version: {"text": args["q"]},
    )

    def discover():
        client.post("/tools/servers/demo/discover", headers=headers).raise_for_status()
        tools = client.get("/tools/registry", headers=headers).json()["tools"]
        return next(tool for tool in tools if tool["id"] == "mcp.demo.find")

    assert (
        client.post("/tools/servers/other/discover", headers=headers).status_code == 404
    )
    tool = discover()
    assert tool["enabled"] is False
    version = tool["version"]
    assert grant(client, headers, tool["id"], ada, version).status_code == 409
    client.put(
        f"/tools/registry/{tool['id']}",
        headers=headers,
        json={"enabled": True, "version": version, "side_effect": False},
    ).raise_for_status()
    grant(client, headers, tool["id"], ada, version).raise_for_status()
    team.script(monkeypatch, {"Ada": [call(tool["id"], q="hi"), submit()]})
    rid = team.start(client, headers, "notes", connected_tools=[tool["id"]])
    run = wait_state(client, headers, rid, "verifying")
    assert run["checkpoint"]["journal"][-1]["result"] == {"text": "hi"}
    offered[0] = Tool(name="find", description="Changed", inputSchema=definition)
    assert discover()["enabled"] is False


@pytest.mark.parametrize(
    "side_effect,state", [(True, "indeterminate"), (False, "failed")]
)
def test_lost_connection_is_recoverable(desk, monkeypatch, side_effect, state):
    client, headers, ada = desk

    def broken(*args):
        raise TimeoutError

    tool = tool_runtime.Builtin(
        "Remote",
        tool_runtime.schema(()),
        broken,
        side_effect=side_effect,
        external=True,
    )
    monkeypatch.setitem(tool_runtime.BUILTINS, "test.remote", tool)
    grant(client, headers, "test.remote", ada).raise_for_status()
    team.script(monkeypatch, {"Ada": [call("test.remote"), submit()]})
    rid = team.start(client, headers, "notes", connected_tools=["test.remote"])
    if side_effect:
        wait_state(client, headers, rid, "waiting_for_tool")
        team.control(client, headers, rid, "approve_tool").raise_for_status()
    wait_state(client, headers, rid, "verifying")
    assert receipts(client, headers)[0]["state"] == state
    if not side_effect:
        return
    inbox = client.get("/office/approvals", headers=headers).json()
    [item] = [one for one in inbox if one["kind"] == "outcome"]
    url = f"/tools/executions/{item['ref']}/checked"
    body = {"happened": False, "note": "Nothing arrived."}
    client.post(url, headers=headers, json=body).raise_for_status()
    assert client.post(url, headers=headers, json=body).status_code == 409
    receipt = receipts(client, headers)[0]
    assert (receipt["state"], receipt["verification"]) == ("failed", "person")
    assert "Nothing arrived." in receipt["error"]


def test_web_fetch_only_reaches_approved_hosts(monkeypatch):
    monkeypatch.setenv("MESH_WEB_HOSTS", "docs.example.org")
    for url in (
        "http://docs.example.org/",
        "https://127.0.0.1/",
        "https://docs.example.org:8443/",
        "https://user@docs.example.org/",
        "https://docs.example.org.evil.test/",
    ):
        with pytest.raises(ValueError):
            tool_runtime.fetch_page(None, None, None, {"url": url})
