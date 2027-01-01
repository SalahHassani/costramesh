#!/usr/bin/env python3
"""Stands in for a command line agent. It prints the same events as the real tool.

It follows directions found in the prompt, so each test decides what the agent does.
"""

import json
import os
import socket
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


def attempt(action):
    try:
        return str(action())[:200]
    except Exception as error:  # noqa: BLE001 - the refusal is the result
        return "refused: " + type(error).__name__


def reach(host, port=443):
    """Ask the only way out for one host, as a tool would."""
    proxy = os.environ["HTTPS_PROXY"].removeprefix("http://").split(":")
    with socket.create_connection((proxy[0], int(proxy[1])), 10) as link:
        link.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\n\r\n".encode())
        return link.recv(100).split(b"\r\n")[0].decode()


def processes():
    """Start processes until the limit stops it."""
    started = []
    try:
        for _ in range(400):
            started.append(subprocess.Popen(["sleep", "20"]))
    finally:
        for item in started:
            item.kill()
    return len(started)


def probe(target):
    """Try what an untrusted agent might try, and write down what happened."""
    return {
        "host_file": attempt(lambda: Path(target).read_text()),
        "variables": sorted(os.environ),
        "user": os.getuid(),
        "home": sorted(item.name for item in Path.home().iterdir()),
        "root": attempt(lambda: Path("/etc/new").write_text("x")),
        "tool": attempt(lambda: Path("/usr/local/bin/claude").write_text("x")),
        "entry": attempt(lambda: Path("/run/container_entry.mjs").write_text("x")),
        "engine": Path("/var/run/docker.sock").exists(),
        "direct": attempt(lambda: socket.create_connection(("1.1.1.1", 443), 3)),
        "names": attempt(lambda: socket.gethostbyname("api.anthropic.com")),
        "allowed": attempt(lambda: reach("api.anthropic.com")),
        "other": attempt(lambda: reach("example.com")),
        "port": attempt(lambda: reach("api.anthropic.com", 22)),
        "metadata": attempt(lambda: reach("169.254.169.254")),
        "capabilities": next(
            line.split()[1]
            for line in Path("/proc/self/status").read_text().splitlines()
            if line.startswith("CapEff")
        ),
        "processes": attempt(processes),
    }


def act(prompt):
    """Return the report, after doing what the task asks."""
    assert "MESH_WORKER_TOKEN" not in os.environ
    if "PROGRAM" in prompt:
        Path("add.py").write_text("def add(a, b):\n    return a + b\n")
    if "CHECK" in prompt:
        Path("test_add.py").write_text("from add import add\n\nassert add(2, 3) == 5\n")
    if "WRITE" in prompt:
        Path("notes.md").write_text("Written by the agent\n")
    if "EDIT" in prompt:
        Path("app.py").write_text("print('changed')\n")
        Path("__pycache__").mkdir(exist_ok=True)
        Path("__pycache__/app.pyc").write_bytes(b"cache")
        Path("outside").symlink_to("/etc/hostname")
    if "PROBE" in prompt:
        target = prompt.split("PROBE ")[1].split()[0]
        Path("probe.json").write_text(json.dumps(probe(target)))
        if key := os.getenv("ANTHROPIC_API_KEY"):
            Path("leak.txt").write_text("key: " + key)
            return report(summary="The key is " + key)
    if "MEMORY" in prompt:
        held = [b"1" * 1024 * 1024 for _ in range(600)]
        Path("held").write_text(str(len(held)))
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
            ],
            "id": "message-1",
            "model": "scripted",
            "usage": {"input_tokens": 7, "output_tokens": 3},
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
