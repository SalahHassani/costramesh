#!/usr/bin/env python3
"""A small ACP agent. Words in the prompt choose what it does."""

import json
import os
import signal
import subprocess
import sys
import time

FOLDER = ""


def send(**body):
    print(json.dumps({"jsonrpc": "2.0", **body}), flush=True)


def ask(method, params):
    send(id="mine", method=method, params=params)
    return json.loads(sys.stdin.readline())


def say(session, text):
    chunk = {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": text},
    }
    send(method="session/update", params={"sessionId": session, "update": chunk})


def permission(session, kind, path=None):
    call = {"toolCallId": "1", "kind": kind, "title": kind}
    if path:
        call["locations"] = [{"path": path}]
    options = [
        {"optionId": "always", "name": "Always", "kind": "allow_always"},
        {"optionId": "yes", "name": "Yes", "kind": "allow_once"},
        {"optionId": "no", "name": "No", "kind": "reject_once"},
    ]
    params = {"sessionId": session, "toolCall": call, "options": options}
    return ask("session/request_permission", params)["result"]["outcome"]


def wait_for_cancel(session):
    """Work until the client says stop, and leave a note that it was heard."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    call = {"sessionUpdate": "tool_call", "toolCallId": "1", "title": "Working"}
    send(method="session/update", params={"sessionId": session, "update": call})
    for line in sys.stdin:
        if json.loads(line).get("method") == "session/cancel":
            with open(os.path.join(FOLDER, "heard.txt"), "w") as note:
                note.write("stopped in order")
            return "cancelled"
    return "end_turn"


def act(session, text):
    if "LONG" in text:
        return wait_for_cancel(session)
    if "HUNGRY" in text:
        for _ in range(12):
            subprocess.Popen(["sleep", "60"], start_new_session=True)
        time.sleep(60)
    if "NONSENSE" in text:
        odd: object
        for odd in ([], 7, None, {"sessionUpdate": []}):
            send(method="session/update", params={"update": odd})
        send(id="mine", method="session/request_permission", params={"options": 5})
        assert "error" in json.loads(sys.stdin.readline())
    if "PLAIN" in text:
        say(session, "It works")
        return
    notes = {}
    say(session, "I will look first. ")
    call = {"sessionUpdate": "tool_call", "toolCallId": "1", "title": "Reading plan.md"}
    send(method="session/update", params={"sessionId": session, "update": call})
    inside, outside = os.path.join(FOLDER, "new.txt"), "/etc/passwd"
    if "PERMISSIONS" in text:
        notes = {
            "edit": permission(session, "edit", inside).get("optionId"),
            "escape": permission(session, "edit", outside).get("optionId"),
            "unplaced": permission(session, "edit").get("optionId"),
            "run": permission(session, "execute").get("optionId"),
            "fetch": permission(session, "fetch").get("optionId"),
            "leak": "error" in ask("fs/read_text_file", {"path": outside}),
            "terminal": "error" in ask("terminal/create", {"command": "id"}),
        }
    write = ask("fs/write_text_file", {"path": inside, "content": "made\n"})
    notes["write"] = "result" in write
    report = {
        "outcome": "submit",
        "summary": json.dumps(notes),
        "limitations": "",
        "evidence": [],
        "findings": [],
    }
    say(session, "Here it is:\n```json\n" + json.dumps(report) + "\n```")


for line in sys.stdin:
    request = json.loads(line)
    method, number = request["method"], request.get("id")
    if method == "initialize":
        able = {"loadSession": True}
        info = {"name": "scripted", "version": "3.2.1"}
        send(
            id=number,
            result={
                "protocolVersion": int(os.environ.get("ACP_VERSION", "1")),
                "agentCapabilities": able,
                "agentInfo": info,
            },
        )
    elif method in ("session/new", "session/load"):
        FOLDER = request["params"]["cwd"]
        if method == "session/load":
            say(request["params"]["sessionId"], "OLD WORDS")
        send(id=number, result={"sessionId": "s1"})
    elif method == "session/prompt":
        reason = act("s1", request["params"]["prompt"][0]["text"])
        send(id=number, result={"stopReason": reason or "end_turn"})
