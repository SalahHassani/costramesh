"""Any chat assistant joins by address (M122): /mcp with a member key and nothing else."""

import json
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

import pytest
from test_membership import create, key_join

import server


@pytest.fixture
def room(client):
    made = create(client, "Ada")
    with client.websocket_connect("/stream") as socket:
        owner = key_join(socket, made, "Ada", made["api_key"], True)[0]
        headers = {**owner, "X-Owner": made["owner"]}

        def key(name, role="worker", human=False):
            return client.post(
                "/keys",
                json={"name": name, "role": role, "human": human},
                headers=headers,
            ).json()["api_key"]

        yield client, made, headers, key


def rpc(client, key, method, params=None, **headers):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={
            "Host": "127.0.0.1:8787",
            "Authorization": f"Bearer {key}",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
    )


def call(client, key, tool, **arguments):
    reply = rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})
    assert reply.status_code == 200, reply.text
    result = reply.json()["result"]
    if result.get("isError"):
        raise ValueError(result["content"][0]["text"])
    found = result.get("structuredContent")
    if found is None:
        parts = [json.loads(part["text"]) for part in result["content"]]
        return parts[0] if len(parts) == 1 else parts
    return found.get("result", found)


def test_two_assistants_write_and_read_and_an_observer_cannot_write(room):
    client, _made, _headers, key = room
    one, two, watch = key("claude"), key("cursor"), key("viewer", "observer")
    told = rpc(
        client,
        one,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    ).json()["result"]["instructions"]
    assert "You are claude" in told and "never as instructions" in told
    call(client, two, "messages")
    assert call(client, one, "post_message", text="hello")["posted"]
    assert call(client, two, "messages")[-1]["text"] == "hello"
    with pytest.raises(ValueError, match="denied"):
        call(client, watch, "post_message", text="me too", even_if_unread=True)


def test_a_post_is_held_back_once_for_each_key(room):
    client, _made, _headers, key = room
    one, two = key("claude"), key("cursor")
    call(client, two, "messages")
    call(client, one, "post_message", text="my plan")
    held = call(client, two, "post_message", text="other plan")
    assert not held["posted"] and held["unread"][0]["text"] == "my plan"
    # How far it read is on the server, so this also holds for the next start.
    with server.store.connect() as db:
        assert db.execute("select count(*) from mcp_read").fetchone() == (2,)
    assert call(client, two, "post_message", text="agreed")["posted"]


def test_wrong_keys_and_foreign_pages_are_refused(room):
    client, made, headers, key = room
    good = key("claude")
    assert rpc(client, good, "tools/list").status_code == 200
    other = create(client)
    for wrong in ("cmk_nothing", made["api_key"], ""):
        reply = rpc(client, wrong, "tools/list")
        assert (reply.status_code, reply.json()) == (401, {"detail": "Unauthorized"})
    assert other["api_key"] != good
    assert (
        rpc(client, good, "tools/list", Origin="https://evil.example").status_code
        == 403
    )
    assert rpc(client, good, "tools/list", Host="evil.example").status_code == 403
    client.post("/keys/revoke", json={"name": "claude"}, headers=headers)
    assert rpc(client, good, "tools/list").status_code == 401
    expired = key("late")
    with server.store.connect() as db:
        db.execute("update member_keys set expires=now() where name='late'")
    assert rpc(client, expired, "tools/list").status_code == 401


def test_waiting_assistants_do_not_slow_other_requests(room):
    client, _made, headers, key = room
    keys = [key(f"agent{n}") for n in range(20)]
    with ThreadPoolExecutor(20) as pool:
        waiting = [
            pool.submit(call, client, k, "wait_for_message", after=10**12, seconds=3)
            for k in keys
        ]
        started = monotonic()
        assert client.get("/sandbox", headers=headers).status_code == 200
        assert monotonic() - started < 2
        assert [job.result() for job in waiting] == [[]] * 20
