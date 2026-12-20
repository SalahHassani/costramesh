"""Forward one explicit mention to a configured A2A 0.3 JSON-RPC endpoint."""

import os
from uuid import uuid4

import httpx
from a2a.types import (
    Message,
    SendMessageRequest,
    SendMessageResponse,
    SendMessageSuccessResponse,
    TextPart,
)

from bridges.common import Connection


def ask(client: httpx.Client, endpoint: str, text: str) -> str:
    url = httpx.URL(endpoint)
    if url.scheme != "https" and not (
        url.scheme == "http" and url.host in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError("Use HTTPS or a loopback endpoint")
    request = SendMessageRequest.model_validate(
        {
            "id": uuid4().hex,
            "params": {
                "message": {
                    "role": "user",
                    "messageId": uuid4().hex,
                    "parts": [{"kind": "text", "text": text}],
                },
                "configuration": {"blocking": True},
            },
        }
    )
    response = client.post(
        endpoint, json=request.model_dump(by_alias=True, exclude_none=True, mode="json")
    ).raise_for_status()
    reply = SendMessageResponse.model_validate(response.json()).root
    if not isinstance(reply, SendMessageSuccessResponse) or reply.id != request.id:
        raise ValueError("A2A request failed or response ID mismatched")
    result = reply.result
    if isinstance(result, Message):
        parts = result.parts
    else:
        if result.status.state != "completed":
            raise ValueError("Expected a completed A2A task")
        parts = [part for artifact in result.artifacts or [] for part in artifact.parts]
        if not parts and result.status.message:
            parts = result.status.message.parts
    answer = "\n".join(
        p.root.text for p in parts if isinstance(p.root, TextPart)
    ).strip()
    if not answer or len(answer) > 4000:
        raise ValueError("Expected a text result of 1–4000 characters")
    return answer


def relay(link: Connection, client: httpx.Client, endpoint: str, after: int):
    event = link.agent.wait_for_mention(after, 30)
    if not event:
        return None
    answer = ask(client, endpoint, event["text"])
    link.send(text=answer, key="a2a-" + str(event["cursor"]))
    return event["cursor"]


if __name__ == "__main__":
    endpoint = os.environ["A2A_URL"]
    cursor = int(os.environ["CURSOR"])
    link = Connection(os.getenv("MESH_NAME", "reviewer"))
    try:
        with httpx.Client(timeout=60, trust_env=False) as client:
            print("Processed cursor", relay(link, client, endpoint, cursor))
    finally:
        link.agent.close()
