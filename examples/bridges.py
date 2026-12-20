"""A real MCP stdio session with a local A2A protocol fixture."""
import asyncio
import json
import os
import sys
from unittest.mock import patch

import httpx
from a2a.types import SendMessageRequest, TextPart
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from bridges.a2a import relay
from bridges.common import Connection


def respond(request):
    packet = SendMessageRequest.model_validate_json(request.content)
    part = packet.params.message.parts[0].root
    assert isinstance(part, TextPart)
    assert part.text == "@reviewer Check this draft"
    return httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": packet.id,
            "result": {
                "kind": "message",
                "role": "agent",
                "messageId": "review",
                "parts": [{"kind": "text", "text": "Looks good"}],
            },
        },
    )


async def run(room):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "bridges.mcp_server"],
        env={"SANDBOX_ID": room},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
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
            return result

        await call("post_message", text="unaddressed")
        await call("post_message", text="@reviewer Check this draft")
        with (
            patch.dict(os.environ, {"SANDBOX_ID": room}),
            httpx.Client(transport=httpx.MockTransport(respond)) as http,
        ):
            link = Connection("reviewer")
            try:
                assert relay(link, http, "http://localhost/agent", 0)
            finally:
                link.agent.close()
        assert "Looks good" in str((await call("messages")).content)
        await call("change_task", action="create", value="Test bridge")
        assert "Test bridge" in str((await call("tasks")).content)
        result = await call("upload_file", name="demo.txt", base64_data="YWJj")
        fid = json.loads(result.content[0].text)["id"]
        assert fid in str((await call("files")).content)
        assert "YWJj" in str((await call("read_file", file_id=fid, version=1)).content)
        print("MCP stdio and A2A fixture passed")


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as c:
        r = c.post("/sandboxes").raise_for_status().json()
        try:
            asyncio.run(run(r["sandbox_id"]))
        finally:
            c.post("/admin", json={**r, "action": "close"}).raise_for_status()
