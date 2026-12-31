"""Isolated coding workspaces, exact verification and human patch review."""

import io
import subprocess
import sys
import zipfile
from pathlib import Path

import office_team as team
import pytest
from fastapi import HTTPException
from office_team import submit
from test_agent_runtime import wait_state
from test_membership import create

from missions import workspaces

FILES = {
    "calc.py": "def add(a, b):\n    return a - b\n",
    "test_calc.py": "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n",
    "README.md": "Calculator\n",
}
IMAGE = "sha256:" + "a" * 64


def archive(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        for path, text in files.items():
            target.writestr(path, text)
    return output.getvalue()


@pytest.fixture
def desk(client, monkeypatch, tmp_path):
    """Replace only the container process. Queueing, receipts and review stay real."""
    monkeypatch.setattr(workspaces, "container", lambda profile: ("docker", IMAGE))

    def execute(profile, image, files, job):
        root = tmp_path / job.hex
        for path, content in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(content)
        done = subprocess.run(
            [sys.executable, "-m", "unittest", "discover"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        return {"passed": done.returncode == 0, "diagnostic": "Ran", "output": ""}

    monkeypatch.setattr(workspaces, "execute", execute)
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        team.mission(client, headers)
        ada = team.agent(client, headers, "Ada")
        team.task(client, headers, "fix", ada)
        project = (
            client.post("/projects?name=calc", headers=headers, content=archive(FILES))
            .raise_for_status()
            .json()
        )
        assert project["languages"] == ["python"]
        yield client, headers, ada, project["id"]


def open_workspace(client, headers, agent, project):
    return (
        client.post(
            f"/projects/{project}/workspaces",
            headers=headers,
            json={"task": "fix", "agent": agent, "profile": "python"},
        )
        .raise_for_status()
        .json()["id"]
    )


def detail(client, headers, wid):
    return (
        client.get(f"/projects/workspaces/{wid}", headers=headers)
        .raise_for_status()
        .json()
    )


def review(client, headers, wid, action, note="Checked", **values):
    return client.post(
        f"/projects/workspaces/{wid}/review",
        headers=headers,
        json={
            "action": action,
            "digest": detail(client, headers, wid)["digest"],
            "note": note,
            **values,
        },
    )


def run_agent(client, headers, agent, monkeypatch, *calls):
    tools = ["code.read", "code.replace", "code.check", "code.write"]
    for tool in tools:
        client.put(
            f"/tools/registry/{tool}/grants",
            headers=headers,
            json={"agent": agent, "version": "1"},
        ).raise_for_status()
    seen = team.script(monkeypatch, {"Ada": [*calls, submit()]})
    rid = team.start(client, headers, "fix", connected_tools=tools, max_steps=10)
    wait_state(client, headers, rid, "verifying")
    return seen["Ada"]


def call(tool, **arguments):
    return {"action": "call_tool", "tool": tool, "arguments": arguments}


def test_agent_fixes_code_and_a_person_approves(desk, monkeypatch):
    client, headers, ada, project = desk
    wid = open_workspace(client, headers, ada, project)
    stale = open_workspace(client, headers, ada, project)
    seen = run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call("code.check", workspace=wid),
        call(
            "code.replace",
            workspace=wid,
            revision=0,
            path="calc.py",
            old="a - b",
            new="a + b",
        ),
        call("code.check", workspace=wid),
        call("code.write", workspace=stale, revision=0, path="notes.md", text="Notes"),
        call("code.write", workspace=stale, revision=0, path="../x", text="Bad"),
    )
    results = [item["result"] for item in seen[-1]["recent_checkpoints"]]
    assert results[0]["check"] == "failed" and results[2]["check"] == "passed"
    assert "error" in results[4]
    item = detail(client, headers, wid)
    assert "+    return a + b" in item["changes"][0]["diff"]
    assert item["verified_by"]
    assert review(client, headers, stale, "approve").status_code == 409
    assert review(client, headers, wid, "approve").json()["version"] == 2
    assert review(client, headers, wid, "approve").status_code == 409
    exported = client.get(f"/projects/{project}/export?version=2", headers=headers)
    with zipfile.ZipFile(io.BytesIO(exported.content)) as files:
        assert b"a + b" in files.read("calc.py")
    assert detail(client, headers, stale)["stale"]
    assert review(client, headers, stale, "approve").status_code == 409
    review(client, headers, stale, "rebase").raise_for_status()
    rebased = detail(client, headers, stale)
    assert not rebased["stale"] and not rebased["verified_by"]
    assert [change["path"] for change in rebased["changes"]] == ["notes.md"]


def test_conflicts_are_reported_instead_of_overwritten(desk, monkeypatch):
    client, headers, ada, project = desk
    first = open_workspace(client, headers, ada, project)
    second = open_workspace(client, headers, ada, project)
    edit = {"revision": 0, "path": "calc.py", "old": "a - b"}
    run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call("code.replace", workspace=first, new="a + b", **edit),
        call("code.check", workspace=first),
        call("code.replace", workspace=second, new="b + a", **edit),
    )
    review(client, headers, first, "approve").raise_for_status()
    assert detail(client, headers, second)["conflicts"] == ["calc.py"]
    assert review(client, headers, second, "rebase").status_code == 409
    assert review(client, headers, second, "request_changes", "").status_code == 422
    assert review(client, headers, second, "reject").json()["state"] == "rejected"


def test_agent_cannot_use_another_agents_workspace(desk, monkeypatch):
    client, headers, ada, project = desk
    ben = team.agent(client, headers, "Ben")
    wid = open_workspace(client, headers, ben, project)
    seen = run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call("code.read", workspace=wid, path="calc.py"),
    )
    assert (
        seen[-1]["recent_checkpoints"][-1]["result"]["error"]
        == "Workspace unavailable."
    )


@pytest.mark.parametrize(
    "files",
    [
        {"../a": "x"},
        {"/a": "x"},
        {".git/config": "x"},
        {"a": "x", "A": "y"},
        {"a": "x", "a/b": "y"},
        {},
    ],
)
def test_unsafe_archives_are_refused(files):
    with pytest.raises(HTTPException):
        workspaces.unpack(archive(files))


def test_links_are_refused():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        target.writestr(link, "/etc/passwd")
    with pytest.raises(HTTPException):
        workspaces.unpack(output.getvalue())


def test_container_command_is_locked_down(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    line = workspaces.command(
        "docker", IMAGE, workspaces.RUNTIMES["python"], Path("/tmp/src"), "name"
    )
    for option in (
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--user=65534:65534",
    ):
        assert option in line
    assert "docker.sock" not in " ".join(line)
    assert "DATABASE_URL" not in workspaces.execution_profiles.runtime_env()
