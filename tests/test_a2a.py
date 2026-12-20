import json

import httpx
import pytest

from bridges.a2a import ask


def test_reject_remote_http():
    with (
        httpx.Client(
            transport=httpx.MockTransport(lambda req: pytest.fail("unexpected request"))
        ) as client,
        pytest.raises(ValueError, match="HTTPS"),
    ):
        ask(client, "http://example.org", "test")


@pytest.mark.parametrize("case", ["wrong-id", "empty", "incomplete", "completed"])
def test_response_contract(case):
    def handle(request):
        rid = json.loads(request.content)["id"]
        result = {
            "kind": "task",
            "id": "one",
            "contextId": "room",
            "status": {"state": "working" if case == "incomplete" else "completed"},
            "artifacts": [
                {
                    "artifactId": "report",
                    "parts": [
                        {"kind": "text", "text": " " if case == "empty" else "Accepted"}
                    ],
                }
            ],
        }
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": "bad" if case == "wrong-id" else rid,
                "result": result,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        if case == "completed":
            assert ask(client, "http://localhost", "test") == "Accepted"
        else:
            with pytest.raises(
                ValueError,
                match={
                    "wrong-id": "mismatched",
                    "empty": "text result",
                    "incomplete": "completed",
                }[case],
            ):
                ask(client, "http://localhost", "test")
