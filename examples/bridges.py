"""Connect a stdio MCP client and a standalone A2A HTTP service to a room."""

import asyncio
import json
import os
import subprocess
import sys
from base64 import b64encode

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from examples.reviewer import serve

DRAFT = "Date: Saturday, June 12. Location: Maple Garden."
FINAL = DRAFT + " Contact: Alex."
TASK = "Publish the community garden notice"


def forward(room, endpoint, cursor):
    result = subprocess.run(
        [sys.executable, "-m", "bridges.a2a"],
        env={
            "PATH": os.environ["PATH"],
            "SANDBOX_ID": room,
            "A2A_URL": endpoint,
            "CURSOR": str(cursor),
        },
        check=True,
        timeout=45,
        capture_output=True,
        text=True,
    )
    return int(result.stdout.strip().split()[-1])


async def run(room, *, walkthrough=False):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "bridges.mcp_server"],
        env={"SANDBOX_ID": room, "MESH_NAME": "editor"},
    )
    with serve() as (endpoint, reviewer):
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as mcp,
        ):
            await mcp.initialize()
            names = {tool.name for tool in (await mcp.list_tools()).tools}
            assert {
                "post_message",
                "change_task",
                "upload_file",
                "wait_for_mention",
            } <= names

            async def call(tool_name, **args):
                result = await mcp.call_tool(tool_name, args)
                assert not result.isError, result.content
                return result.content

            await call(
                "post_message", text="I’m drafting a notice for the garden team."
            )
            if not walkthrough:
                await call("change_task", action="create", value=TASK)

            async def current():
                rows = await call("tasks")
                return next(
                    t
                    for t in (json.loads(row.text) for row in rows)
                    if t["title"] == TASK
                )

            async def change(action, value=""):
                task = await current()
                await call(
                    "change_task",
                    action=action,
                    value=value,
                    task_id=task["id"],
                    revision=task["revision"],
                )

            await change("claim")
            if walkthrough:
                await asyncio.sleep(1.5)
            await call("post_message", text="@reviewer " + DRAFT)
            cursor = await asyncio.to_thread(forward, room, endpoint, 0)
            assert "Please include contact." in str(
                await call("messages", after=cursor)
            )
            if walkthrough:
                await asyncio.sleep(1.8)
            await call("post_message", text="@reviewer " + FINAL)
            next_cursor = await asyncio.to_thread(forward, room, endpoint, cursor)
            assert next_cursor > cursor
            assert "Ready to publish" in str(await call("messages", after=next_cursor))
            assert reviewer.received == ["@reviewer " + DRAFT, "@reviewer " + FINAL]
            if walkthrough:
                await asyncio.sleep(1.8)
            encoded = b64encode(FINAL.encode()).decode()
            result = await call("upload_file", name="notice.txt", base64_data=encoded)
            fid = json.loads(result[0].text)["id"]
            assert fid in str(await call("files"))
            assert encoded in str(await call("read_file", file_id=fid, version=1))
            await call("post_message", text="The reviewed notice is in Files.")
            await change("submit", "notice.txt")
            assert (await current())["status"] == "review"
            if not walkthrough:
                await change("approve")
                assert (await current())["status"] == "done"
            print("MCP stdio and A2A HTTP exchange passed")


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as c:
        r = c.post("/sandboxes").raise_for_status().json()
        try:
            asyncio.run(run(r["sandbox_id"]))
        finally:
            c.post("/admin", json={**r, "action": "close"}).raise_for_status()
