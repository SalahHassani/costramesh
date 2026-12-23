"""The local worker against a real sandbox, with a scripted command line tool."""

import io
import os
import threading
import time
import zipfile
from pathlib import Path

import psutil  # type: ignore[import-untyped]
import pytest
from gateway_worker import archive, connect
from office_team import WORK, control, mission, owner, start, task
from test_membership import create

from bridges import storage
from bridges import worker as supervisor
from bridges.runtimes import RUNTIMES, Options, environment

CLI = Path(__file__).with_name("scripted_cli.py")


@pytest.fixture
def desk(client, tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "NOTE_SECONDS", 0.1)
    monkeypatch.setenv("MESH_WORKER_TOKEN", "must-not-reach-the-tool")
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, link = connect(client, headers, "Builder", WORK)
        yield Desk(client, headers, aid, link.token, tmp_path)


class Desk:
    def __init__(self, client, headers, aid, token, folder):
        self.client, self.headers, self.aid = client, headers, aid
        self.token, self.folder = token, folder

    def worker(self, runtime="claude", name="agent", **values):
        return supervisor.Worker(
            supervisor.Gateway(self.client, self.token),
            RUNTIMES[runtime](str(self.tool(runtime))),
            self.folder / name,
            values.pop("options", Options()),
            **values,
        )

    def tool(self, runtime):
        """The scripted tool behaves like the program it is named after."""
        path = self.folder / runtime
        if not path.is_symlink():
            path.symlink_to(CLI)
        return path

    def ask(self, key, instructions, **values):
        task(self.client, self.headers, key, self.aid, instructions=instructions)
        return start(self.client, self.headers, key, allow_provider=True, **values)

    def run(self, rid):
        return self.client.get(f"/runtime/runs/{rid}", headers=self.headers).json()

    def wait(self, test, message="The run did not reach the expected state."):
        for _ in range(200):
            if test():
                return
            time.sleep(0.05)
        pytest.fail(message)


def test_worker_returns_files_usage_and_a_report(desk):
    rid = desk.ask("write", "WRITE a note")
    assert desk.worker().run(once=True) == ""
    run = desk.run(rid)
    assert run["state"] == "verifying"
    submission = run["checkpoint"]["submission"]
    assert [item["name"] for item in submission["artifacts"]] == ["notes.md"]
    receipt = run["steps"][0]["receipt"]
    assert (receipt["input_tokens"], receipt["cached_input_tokens"]) == (60, 30)
    assert (receipt["cost_usd"], receipt["model"]) == (0.01, "scripted")
    state = desk.client.get("/gateway", headers=desk.headers).json()[0]["workers"][0]
    assert (state["runtime"], state["version"], state["online"]) == (
        "claude-code",
        "9.9.9",
        True,
    )


def test_worker_returns_code_changes_without_caches_or_links(desk):
    client, headers = desk.client, desk.headers
    project = client.post(
        "/projects?name=App", headers=headers, content=archive(app_py="print('old')\n")
    ).json()["id"]
    task(client, headers, "code", desk.aid, instructions="EDIT the program")
    wid = client.post(
        f"/projects/{project}/workspaces",
        headers=headers,
        json={"task": "code", "agent": desk.aid, "profile": "python"},
    ).json()["id"]
    rid = start(client, headers, "code", allow_provider=True)
    desk.worker().run(once=True)
    submission = desk.run(rid)["checkpoint"]["submission"]
    assert submission["workspace"] == {"id": wid, "revision": 1}
    assert "outside" in submission["limitations"]
    detail = client.get(f"/projects/workspaces/{wid}", headers=headers).json()
    assert [item["path"] for item in detail["changes"]] == ["app.py"]


def test_answered_question_continues_the_same_session(desk):
    rid = desk.ask("ask", "ASK first")
    desk.worker().run(once=True)
    run = desk.run(rid)
    assert (run["state"], run["checkpoint"]["reason"]) == (
        "waiting_for_human",
        "Which colour?",
    )
    control(
        desk.client, desk.headers, rid, "answer", message="Use blue"
    ).raise_for_status()
    desk.worker().run(once=True)
    assert desk.run(rid)["checkpoint"]["submission"]["summary"] == "Resumed"


def test_cancel_stops_the_tool_and_everything_it_started(desk):
    rid = desk.ask("hang", "HANG")
    worker = desk.worker()
    thread = threading.Thread(target=worker.run, args=(True,))
    # The first heartbeat after the cancellation ends the process.
    register = worker.register

    def quick():
        register()
        worker.beating = 0.2

    worker.register = quick
    thread.start()
    marker = desk.folder / "agent" / "runs" / rid / "work" / "child.pid"
    desk.wait(lambda: marker.exists() and marker.read_text())
    child = int(marker.read_text())
    desk.wait(lambda: desk.run(rid)["checkpoint"].get("progress") == "Reading plan.md")
    control(desk.client, desk.headers, rid, "cancel").raise_for_status()
    thread.join(20)
    assert not thread.is_alive()
    assert not psutil.pid_exists(child) or (
        psutil.Process(child).status() == psutil.STATUS_ZOMBIE
    )
    assert desk.run(rid)["state"] == "cancelled"


def test_usage_limit_and_timeout_do_not_start_the_tool_again(desk):
    rid = desk.ask("limit", "LIMIT")
    desk.worker().run(once=True)
    run = desk.run(rid)
    assert (run["state"], run["checkpoint"]["reason"]) == (
        "failed",
        "Usage limit reached",
    )
    rid = desk.ask("slow", "HANG")
    desk.worker(timeout=1).run(once=True)
    assert desk.run(rid)["state"] == "failed"


def test_codex_uses_the_same_gateway(desk):
    rid = desk.ask("write", "WRITE a note")
    desk.worker("codex").run(once=True)
    run = desk.run(rid)
    assert run["steps"][0]["route"]["runtime"] == "codex"
    assert run["steps"][0]["receipt"]["cached_input_tokens"] == 40
    assert run["checkpoint"]["submission"]["artifacts"][0]["name"] == "notes.md"
    control(
        desk.client, desk.headers, rid, "revise", message="Again"
    ).raise_for_status()
    desk.worker("codex").run(once=True)
    assert desk.run(rid)["checkpoint"]["submission"]["summary"] == "Resumed"
    rid = desk.ask("limit", "LIMIT")
    desk.worker("codex").run(once=True)
    assert desk.run(rid)["state"] == "failed"


def test_codex_sandbox_follows_the_run(tmp_path):
    runtime = RUNTIMES["codex"](str(CLI))
    folder = tmp_path / "work"
    for access, mode in (("write", "workspace-write"), ("read", "read-only")):
        command = runtime.command(
            {"policy": {"access": access}}, folder, None, Options()
        )
        assert f'sandbox_mode="{mode}"' in command
    resumed = runtime.command({"policy": {"access": "read"}}, folder, "t-1", Options())
    assert resumed[1:3] == ["exec", "resume"] and resumed[-2:] == ["t-1", "-"]
    assert 'sandbox_mode="read-only"' in resumed


def test_two_runtimes_work_at_the_same_time(desk):
    """Both tools run before either finishes, each with its own agent and folder."""
    client, headers = desk.client, desk.headers
    other, link = connect(client, headers, "Reviewer")
    first = desk.ask("one", "HANG")
    task(client, headers, "two", other, instructions="HANG")
    second = start(client, headers, "two", allow_provider=True)
    claude = desk.worker("claude", "claude-agent")
    codex = supervisor.Worker(
        supervisor.Gateway(client, link.token),
        RUNTIMES["codex"](str(desk.tool("codex"))),
        desk.folder / "codex-agent",
        Options(),
    )
    threads = [
        threading.Thread(target=item.run, args=(True,)) for item in (claude, codex)
    ]
    for thread in threads:
        thread.start()
    desk.wait(
        lambda: all(desk.run(rid)["state"] == "running" for rid in (first, second))
    )
    folders = [desk.folder / f"{name}-agent/runs" for name in ("claude", "codex")]
    desk.wait(lambda: all(list(path.glob("*/work/child.pid")) for path in folders))
    claude.stop("Stopped by the test.")
    assert desk.run(second)["state"] == "running"
    codex.stop("Stopped by the test.")
    for thread in threads:
        thread.join(20)
    assert {desk.run(rid)["state"] for rid in (first, second)} == {"ready"}


def test_one_folder_serves_one_worker(desk):
    first = desk.worker()
    with pytest.raises(RuntimeError):
        desk.worker()
    first.lock.close()
    again = desk.worker()
    assert again.instance == first.instance
    again.lock.close()


def test_revoked_worker_stops(desk):
    path = f"/gateway/agents/{desk.aid}/credentials"
    cid = desk.client.get("/gateway", headers=desk.headers).json()[0]["credentials"][0]
    desk.client.delete(f"{path}/{cid['id']}", headers=desk.headers).raise_for_status()
    assert "credential" in desk.worker().run()


def test_commands_need_both_sides(tmp_path, monkeypatch):
    runtime = RUNTIMES["claude"](str(CLI))
    job = {"policy": {"access": "write", "commands": True}}
    tools = runtime.command(job, tmp_path, None, Options())
    assert "Bash" not in " ".join(tools) and "bypassPermissions" not in tools
    assert "Bash" in runtime.command(job, tmp_path, None, Options(commands=True))
    read = runtime.command({"policy": {"access": "read"}}, tmp_path, None, Options())
    assert "Read,Glob,Grep" in read
    monkeypatch.setenv("ANTHROPIC_API_KEY", "private")
    assert "ANTHROPIC_API_KEY" not in environment()
    assert environment(["ANTHROPIC_API_KEY"])["ANTHROPIC_API_KEY"] == "private"


def test_addresses_and_archives_are_checked(tmp_path):
    assert supervisor.address("ws://127.0.0.1:8787") == "http://127.0.0.1:8787"
    for url in ("http://example.com", "file:///etc", "https://a:b@example.com"):
        with pytest.raises(ValueError):
            supervisor.address(url)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as target:
        target.writestr("../escape", "x")
    with pytest.raises(ValueError):
        storage.unpack(data, tmp_path)
    token = tmp_path / "token"
    token.write_text("secret")
    os.chmod(token, 0o644)
    with pytest.raises(PermissionError):
        supervisor.credential(token)
