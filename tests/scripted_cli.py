#!/usr/bin/env python3
"""Stands in for a command line agent. It prints the same events as the real tool.

It follows directions found in the prompt, so each test decides what the agent does.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def say(**event):
    print(json.dumps(event), flush=True)


def report(outcome="submit", summary="Done", **values):
    return {
        "outcome": outcome,
        "summary": summary,
        "limitations": "",
        "evidence": [],
        "findings": [],
        **values,
    }


def act(prompt):
    """Return the report, after doing what the task asks."""
    assert "MESH_WORKER_TOKEN" not in os.environ
    if "WRITE" in prompt:
        Path("notes.md").write_text("Written by the agent\n")
    if "EDIT" in prompt:
        Path("app.py").write_text("print('changed')\n")
        Path("__pycache__").mkdir(exist_ok=True)
        Path("__pycache__/app.pyc").write_bytes(b"cache")
        Path("outside").symlink_to("/etc/hostname")
    if "GROW" in prompt:
        Path("app.py").write_text("x" * 600_000)
    if "FILL" in prompt:
        Path("large.bin").write_bytes(b"1" * 8 * 1024 * 1024)
        time.sleep(60)
    if "HANG" in prompt:
        child = subprocess.Popen(["sleep", "300"])
        Path("child.pid").write_text(str(child.pid))
        time.sleep(300)
    if "ASK" in prompt and "Use blue" not in prompt:
        return report("question", "Which colour?")
    return report(summary="Resumed" if RESUMED else "Done")


def claude(arguments):
    if arguments[:1] == ["--version"]:
        print("9.9.9 (Scripted)")
        return
    if arguments[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True}))
        return
    assert "bypassPermissions" not in arguments and "--restricted" in arguments
    prompt = sys.stdin.read()
    say(type="system", subtype="init", session_id="session-1")
    say(
        type="assistant",
        session_id="session-1",
        message={
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {"file_path": "/x/plan.md"},
                }
            ]
        },
    )
    if "LIMIT" in prompt:
        say(
            type="result",
            subtype="success",
            is_error=True,
            result="Usage limit reached",
        )
        return
    result = act(prompt)
    say(
        type="result",
        subtype="success",
        is_error=False,
        session_id="session-1",
        structured_output=result,
        total_cost_usd=0.01,
        modelUsage={"scripted": {}},
        usage={
            "input_tokens": 10,
            "cache_creation_input_tokens": 20,
            "cache_read_input_tokens": 30,
            "output_tokens": 5,
        },
    )


def codex(arguments):
    if arguments[:1] == ["--version"]:
        print("codex-cli 8.8.8")
        return
    if arguments[:2] == ["login", "status"]:
        print("Logged in")
        return
    assert "--dangerously-bypass-approvals-and-sandbox" not in arguments
    assert 'approval_policy="never"' in arguments
    prompt = sys.stdin.read()
    say(type="thread.started", thread_id="thread-1")
    if "LIMIT" in prompt:
        say(type="turn.failed", error={"message": "You hit your usage limit"})
        sys.exit(1)
    command = {"type": "command_execution", "command": "ls"}
    say(type="item.started", item=command)
    result = act(prompt)
    text = json.dumps(result)
    say(type="item.completed", item={"type": "agent_message", "text": text})
    usage = {"input_tokens": 50, "cached_input_tokens": 40, "output_tokens": 6}
    say(type="turn.completed", usage=usage)


RESUMED = "resume" in sys.argv or "--resume" in sys.argv
if __name__ == "__main__":
    run = codex if Path(sys.argv[0]).name == "codex" else claude
    run(sys.argv[1:])
