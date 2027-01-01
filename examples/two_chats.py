"""The two-chat job, through /mcp only: python -m examples.two_chats (M125).

Sam asks for a small program that reads shared expenses from a CSV file and says who owes
whom. Two assistants, Ada and Ben, get nothing but the address and their keys. By default
they are scripted, so no model is called. With --agent claude two Claude Code processes
use your own sign-in, each stopped at --calls turns. Start the server first."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from websockets.sync.client import connect

REQUEST = (
    "Write split.py, which reads shared expenses from a CSV file with the columns "
    "payer,amount and says who owes whom, with a test. Ada writes, Ben checks."
)
PROGRAM = """import csv
import sys


def settle(rows):
    paid = {}
    for row in rows:
        paid[row["payer"]] = paid.get(row["payer"], 0) + round(float(row["amount"]) * 100)
    share = sum(paid.values()) // len(paid)
    owes = sorted([share - v, k] for k, v in paid.items() if v < share)
    gets = sorted([v - share, k] for k, v in paid.items() if v > share)
    found = []
    while owes and gets:
        amount = min(owes[-1][0], gets[-1][0])
        found.append(f"{owes[-1][1]} owes {gets[-1][1]} {amount / 100:.2f}")
        for side in (owes, gets):
            side[-1][0] -= amount
            if not side[-1][0]:
                side.pop()
    return found


if __name__ == "__main__":
    with open(sys.argv[1], newline="") as file:
        print("\\n".join(settle(csv.DictReader(file))))
"""
EXPENSES = "payer,amount\nann,30\nbob,0\n"
EXPECTED = "bob owes ann 15.00"


class Sam:
    """The person: makes the sandbox, adds two assistants and decides in Review."""

    def __init__(self, url):
        self.url = url
        self.http = httpx.Client(base_url=url, trust_env=False, timeout=30)
        made = self.post("/sandboxes", {
            "name": "Sam", "security": "key", "goal": REQUEST
        })  # fmt: skip
        self.owner = made["owner"]
        self.page = connect(
            url.replace("http", "ws", 1) + "/stream", proxy=None
        ).__enter__()
        self.page.send(json.dumps({
            "sandbox_id": made["sandbox_id"], "name": "Sam",
            "api_key": made["api_key"], "human": True,
        }))  # fmt: skip
        self.http.headers["Authorization"] = json.loads(self.page.recv())[
            "authorization"
        ]

    def post(self, path, data, **headers):
        reply = self.http.post(path, json=data, headers=headers)
        return reply.raise_for_status().json()

    def get(self, path):
        return self.http.get(path).raise_for_status().json()

    def key(self, name):
        data = {"name": name, "role": "worker", "human": False, "hours": 2}
        return self.post("/keys", data, **{"X-Owner": self.owner})["api_key"]


async def scripted(url, keys, sam, count):
    """Ada and Ben as fixed steps, so the path is the same on every run."""

    async def call(who, tool, **arguments):
        count["tool calls"] += 1
        async with (
            httpx.AsyncClient(
                headers={"Authorization": "Bearer " + keys[who]}, trust_env=False
            ) as client,
            streamable_http_client(url + "/mcp", http_client=client) as (r, w, _),
            ClientSession(r, w) as session,
        ):
            await session.initialize()
            result = await session.call_tool(tool, arguments)
        # The tools answer with text, never with a picture or sound.
        text = getattr(result.content[0], "text", "") if result.content else ""
        if result.isError:
            raise RuntimeError(text)
        return json.loads(text) if text.startswith(("{", "[")) else text

    plan = "split.py takes the CSV path and prints one 'x owes y 0.00' line each."
    made = await call("Ada", "propose_agreement", topic="interface", text=plan)
    await call("Ben", "agree", agreement_id=made["id"], revision=1)
    await call(
        "Ada",
        "suggest_tasks",
        items=[{"title": "Write split.py", "doer": "Ada", "role": "builder"}],
    )
    [entry] = sam.get("/suggestions")
    sam.post(f"/suggestions/{entry['id']}", {"accept": [0]})
    [task] = sam.get("/tasks")
    await call(
        "Ada",
        "change_task",
        action="accept",
        task_id=task["id"],
        revision=task["revision"],
    )
    file = await call("Ada", "upload_file", name="split.py", text=PROGRAM)
    await call("Ada", "post_message", text="split.py is uploaded. Ben, please read it.")
    await call("Ben", "messages")
    await call("Ben", "read_text", file_id=file["id"], version=1)
    await call("Ben", "post_message", text="Read. It matches the agreement.")
    await call("Ada", "messages")
    await call(
        "Ada",
        "hand_in",
        task_id=task["id"],
        revision=task["revision"] + 1,
        summary="split.py is ready.",
        files=[{"id": file["id"], "version": 1}],
        checks=[{"name": "Ben read the code", "result": "passed"}],
    )


def claude(url, keys, calls):
    """Two Claude Code processes with the person's own sign-in."""
    jobs = []
    with tempfile.TemporaryDirectory() as folder:
        for name, part in (("Ada", "write the program"), ("Ben", "check Ada's work")):
            config = Path(folder, name + ".json")
            server = {
                "type": "http",
                "url": url + "/mcp",
                "headers": {"Authorization": "Bearer " + keys[name]},
            }
            config.touch(mode=0o600)
            config.write_text(json.dumps({"mcpServers": {"costramesh": server}}))
            prompt = (
                f"You are {name} in a CostraMesh sandbox. Your part: {part}. Use only "
                "the costramesh tools. Read the goal, agree, work and hand in."
            )
            jobs.append(
                subprocess.Popen(
                    [
                        "claude",
                        "-p",
                        prompt,
                        "--strict-mcp-config",
                        "--mcp-config",
                        str(config),
                        "--allowedTools",
                        "mcp__costramesh",
                        "--max-turns",
                        str(calls),
                    ],
                    cwd=folder,
                )
            )
        for job in jobs:
            job.wait(timeout=1800)


def works(sam, task):
    """Run the handed-in program on our own two rows. Only for the scripted one: code
    that a model wrote is not run on your computer by this script."""
    [file] = sam.get(f"/results/{task}")["files"]
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "split.py").write_text(file["text"])
        Path(folder, "e.csv").write_text(EXPENSES)
        done = subprocess.run(
            [sys.executable, "-I", "split.py", "e.csv"],
            check=False,
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=20,
            env={},
        )
    return done.stdout.strip() == EXPECTED


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", default=os.getenv("MESH_HTTP", "http://127.0.0.1:8787")
    )
    parser.add_argument("--agent", choices=["scripted", "claude"], default="scripted")
    parser.add_argument("--calls", type=int, default=30)
    args = parser.parse_args(argv)
    if args.agent == "claude":
        print(
            "This starts two Claude Code processes with YOUR sign-in. It uses your plan "
            f"or API account, at most {args.calls} turns each."
        )
    sam = Sam(args.url)
    keys = {name: sam.key(name) for name in ("Ada", "Ben")}
    count = {"tool calls": 0}
    started = time.monotonic()
    if args.agent == "claude":
        claude(args.url, keys, args.calls)
    else:
        asyncio.run(scripted(args.url, keys, sam, count))
    seconds = time.monotonic() - started
    for entry in sam.get("/suggestions"):
        print("Waiting in Review: suggested tasks", entry["items"])
    handed = [task for task in sam.get("/tasks") if task.get("hand_in")]
    found = {
        "messages": len(sam.get("/messages?before=9223372036854775807")),
        "changed agreements": sum(a["revision"] - 1 for a in sam.get("/agreements")),
        "tool calls": count["tool calls"] or "not counted",
        "seconds": round(seconds, 1),
        "handed in": len(handed),
        "program right": works(sam, handed[0]["id"])
        if handed and args.agent == "scripted"
        else "not run",
    }
    for name, value in found.items():
        print(f"{name}: {value}")
    return found


if __name__ == "__main__":
    main()
