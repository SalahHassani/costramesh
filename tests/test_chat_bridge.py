"""What a chat assistant meets when it joins through the MCP server."""

import asyncio
import json
from base64 import b64encode
from types import SimpleNamespace
from typing import Any, cast

import pytest

from bridges.mcp_server import create_server
from knowledge import reading


class Room:
    """A room that the test fills, in place of a server."""

    def __init__(self):
        self.name, self.log, self.saved = "Ada", [], {}

    def say(self, name, text):
        self.log.append({"cursor": len(self.log) + 1, "identity": name, "text": text})

    def messages(self, after=0):
        return [m for m in self.log if m["cursor"] > after][:100]

    def newest(self):
        return self.log[-100:]

    def wait_for_mention(self, after, seconds):
        return next(
            (m for m in self.messages(after) if "@" + self.name in m["text"]), None
        )

    def upload(self, name, data, base):
        self.saved[name] = data
        return {"id": "a" * 32, "version": base + 1}

    def download(self, item):
        return self.saved["last"]

    def call(self, path):
        return {**reading.read("last.txt", self.saved["last"]), "next": None}


@pytest.fixture
def desk():
    room = Room()
    room.say("Sam", "An old message")

    def send(**args):
        room.say("Ada", args["text"])
        return {"type": "ack"}

    app = create_server(cast(Any, SimpleNamespace(agent=room, send=send)))

    def call(tool, **args):
        answer = asyncio.run(app.call_tool(tool, args))
        if isinstance(answer, tuple):
            return answer[1]["result"]
        return json.loads(answer[0].text)

    return room, call, app


def test_a_message_that_crosses_another_is_held_back_once(desk):
    room, call, _app = desk
    call("messages")
    room.say("Ben", "I propose read_expenses(path)")
    held = call("post_message", text="I propose parse(text)")
    assert held["posted"] is False
    assert [m["identity"] for m in held["unread"]] == ["Ben"]
    assert len(room.log) == 2
    # Having seen it, the agent decides again and the message goes out.
    assert call("post_message", text="Agreed, yours")["posted"]
    assert room.log[-1]["text"] == "Agreed, yours"


def test_what_was_there_before_or_was_read_or_is_its_own_holds_nothing(desk):
    room, call, _app = desk
    assert call("post_message", text="Hello")["posted"]
    assert call("post_message", text="One more thing")["posted"]
    room.say("Ben", "@Ada ready?")
    assert call("wait_for_mention", after=3)["text"] == "@Ada ready?"
    assert call("post_message", text="Yes")["posted"]
    room.say("Ben", "An aside")
    assert call("post_message", text="Anyway", even_if_unread=True)["posted"]


def test_it_can_wait_for_any_message_of_somebody_else(desk):
    room, call, _app = desk
    call("post_message", text="Hello")
    assert call("wait_for_message", after=1, seconds=0) == []
    room.say("Ben", "No name in this one")
    assert [m["identity"] for m in call("wait_for_message", after=1, seconds=5)] == [
        "Ben"
    ]
    assert call("post_message", text="I saw it")["posted"]


def test_text_files_need_no_base64_by_hand(desk):
    room, call, _app = desk
    call("upload_file", name="a.py", text="print('é')\n")
    assert room.saved["a.py"] == "print('é')\n".encode()
    call("upload_file", name="b.bin", base64_data=b64encode(b"\xff").decode())
    assert room.saved["b.bin"] == b"\xff"
    room.saved["last"] = "é".encode()
    assert call("read_text", file_id="a" * 32, version=1) == "é"
    for wrong in ({}, {"text": "a", "base64_data": "YQ=="}):
        with pytest.raises(Exception, match="either text or base64_data"):
            call("upload_file", name="c", **wrong)


def test_the_task_tool_names_every_action(desk):
    described = next(
        t.description
        for t in asyncio.run(desk[2].list_tools())
        if t.name == "change_task"
    )
    for action in [
        "create",
        "offer",
        "handoff",
        "claim",
        "accept",
        "decline",
        "progress",
        "block",
        "resume",
        "submit",
        "approve",
        "revise",
        "cancel",
    ]:
        assert action in described


def test_a_refused_task_action_says_who_may_do_it(client):
    room = client.post("/sandboxes", json={"security": "key", "name": "Sam"}).json()

    def join(ws, name, key, human):
        ws.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": name,
                "api_key": key,
                "human": human,
                "capabilities": ["tasks"],
            }
        )
        return {"Authorization": ws.receive_json()["authorization"]}

    with client.websocket_connect("/stream") as sam:
        owner = join(sam, "Sam", room["api_key"], True) | {"X-Owner": room["owner"]}
        key = client.post("/keys", headers=owner, json={"name": "Ada"}).json()
        with client.websocket_connect("/stream") as ada:
            join(ada, "Ada", key["api_key"], False)
            ada.send_json({"action": "create", "value": "Write it", "key": "one"})
            while (event := ada.receive_json())["type"] != "error":
                pass
    assert "Only a coordinator may create tasks" in event["message"]
    assert "Ada is worker. Ask Sam in the chat." in event["message"]
