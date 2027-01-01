"""One clear result (M125): exact versions, changes, and files that never run."""

import os
import socket
import subprocess
import sys
import time

import httpx
from test_mcp_http import call, room  # noqa: F401

from examples import two_chats


def handed(client, headers, key, files, checks=()):
    one = key("claude")
    call(client, one, "suggest_tasks", items=[{"title": "Notice", "doer": "claude"}])
    client.post("/suggestions/1", json={"accept": [0]}, headers=headers)
    [task] = client.get("/tasks", headers=headers).json()
    call(client, one, "change_task", action="accept", task_id=task["id"], revision=2)
    made = []
    for name, versions in files:
        for base, text in enumerate(versions):
            file = call(client, one, "upload_file", name=name, text=text, base=base)
        made.append({"id": file["id"], "version": file["version"]})
    working = client.get("/now", headers=headers).json()
    call(
        client, one, "hand_in", task_id=task["id"], revision=3, summary="Done",
        files=made, checks=list(checks),
    )  # fmt: skip
    return one, task["id"], working


def test_the_result_shows_the_accepted_version_and_its_changes(room):  # noqa: F811
    client, _made, headers, key = room
    one, task, working = handed(
        client, headers, key, [("notice.txt", ["Saturday\n", "Sunday\n"])]
    )
    assert [(w["name"], w["silent"]) for w in working] == [("claude", False)]
    call(client, one, "upload_file", name="notice.txt", text="Monday\n", base=2)
    found = client.get(f"/results/{task}", headers=headers).json()
    [file] = found["files"]
    assert (file["version"], file["text"]) == (2, "Sunday\n")
    assert "-Saturday" in file["diff"] and "Monday" not in str(found["files"])
    assert found["checks"] == [] and found["by"] == "claude"
    assert [step["did"] for step in found["who"]][-1] == "submit"


def test_a_file_named_like_a_script_is_only_text(room):  # noqa: F811
    client, _made, headers, key = room
    _one, task, _ = handed(
        client, headers, key,
        [("x.svg", ["<svg onload=alert(1)>"]), ("y.html", ["<script>1</script>"])],
    )  # fmt: skip
    found = client.get(f"/results/{task}", headers=headers).json()
    assert [f["image"] for f in found["files"]] == [False, False]
    for file in found["files"]:
        reply = client.get(f"/files/{file['id']}/1", headers=headers)
        assert reply.headers["content-type"] == "application/octet-stream"
        assert "attachment" in reply.headers["content-disposition"]


def test_the_two_chat_job_runs_with_address_and_keys_only(tmp_path):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    env = {**os.environ, "PG_LOCAL_DIR": str(tmp_path / "db")}
    env.pop("DATABASE_URL", None)
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server:app", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/health", trust_env=False)
                break
            except httpx.TransportError:
                time.sleep(0.2)
        found = two_chats.main(["--url", f"http://127.0.0.1:{port}"])
    finally:
        server.terminate()
        server.wait(30)
    assert found["handed in"] == 1 and found["program right"] is True
    assert found["changed agreements"] == 0
