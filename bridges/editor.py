"""Text-only ACP v1 stdio adapter and one-shot JSON CLI for protected task workers."""

import json
import os
import sys
from uuid import uuid4

import httpx

from bridges.common import Connection


def command(link, data):
    agent = link.agent
    op = data["op"]
    if op == "tasks":
        return agent.tasks()
    if op == "events":
        return agent.wait_for_task(
            after=data["after"], timeout=0, task_id=data.get("task", "")
        )
    if op == "coding":
        return agent.coding()
    if op == "change":
        return agent.code_change(data["id"])
    if op in ("stage", "release"):
        claim = next(
            c
            for c in agent.coding()["claims"]
            if c["lease"] == data["lease"] and c["candidate"] == data["previous"]
        )
        if op == "release":
            agent.release_code(claim)
            return {"released": True}
        return agent.stage_code(
            claim,
            data["path"],
            data["text"],
            data["head"],
            reconcile=data.get("reconcile", False),
        )
    if op == "scope":
        return agent.claim_code(data, data["scope"])
    if op in ("claim", "accept", "submit", "progress", "block", "resume"):
        return link.send(
            action=op,
            item={"id": data["id"], "revision": data["revision"]},
            key=data["key"],
            value=data.get("value", ""),
        )
    raise ValueError("Unsupported operation")


def dispatch(link, sessions, request, emit):
    method = request["method"]
    p = request.get("params", {})
    if method == "initialize":
        return {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
    if method == "session/new":
        if len(sessions) >= 32 or p.get("mcpServers"):
            raise ValueError
        sid = uuid4().hex
        sessions.add(sid)
        return {"sessionId": sid}
    if method == "session/prompt" and p["sessionId"] in sessions:
        (block,) = p["prompt"]
        if block["type"] != "text":
            raise ValueError
        result = command(link, json.loads(block["text"]))
        emit(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": p["sessionId"],
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": json.dumps(result)},
                    },
                },
            }
        )
        return {"stopReason": "end_turn"}
    raise ValueError


def main():
    if not os.getenv("MESH_API_KEY"):
        raise SystemExit("Protected worker key required")
    link = Connection(os.environ["MESH_NAME"])

    def emit(msg):
        print(json.dumps(msg), flush=True)

    try:
        if sys.argv[1:] == ["--cli"]:
            emit(command(link, json.load(sys.stdin)))
            return
        sessions: set[str] = set()
        for line in sys.stdin:
            rid = None
            try:
                request = json.loads(line)
                if "id" not in request:
                    continue
                rid = request["id"]
                result = dispatch(link, sessions, request, emit)
                emit({"jsonrpc": "2.0", "id": rid, "result": result})
            except (LookupError, TypeError, ValueError, StopIteration, httpx.HTTPError):
                emit(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": {
                            "code": -32602,
                            "message": "Check operation, access and latest revision.",
                        },
                    }
                )
    finally:
        link.agent.close()


if __name__ == "__main__":
    main()
