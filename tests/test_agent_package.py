"""The small package installs alone and holds no part of the server (M101)."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import venv
import zipfile
from pathlib import Path

import httpx
import pytest
import uvicorn
from websockets.sync.client import connect

import agent_package
import server


def test_the_package_runs_without_the_repository(tmp_path):
    wheel = agent_package.build(tmp_path / "dist")
    assert wheel.read_bytes() == agent_package.build(tmp_path / "again").read_bytes()
    names = zipfile.ZipFile(wheel).namelist()
    assert not {"server.py", "gateway.py", "schema.py", "access_control.py"} & set(
        names
    )

    # Its modules find each other with nothing else from the repository on the path.
    folder = tmp_path / "installed"
    zipfile.ZipFile(wheel).extractall(folder)
    venv.create(tmp_path / "bare", with_pip=False)
    packages = [item for item in sys.path if item.endswith("site-packages")]
    script = (
        "import sys; sys.path[:0] = sys.argv[1:]; "
        "import join, bridges.worker, bridges.remote; "
        "assert 'server' not in sys.modules and 'fastapi' not in sys.modules; "
        "bridges.worker.main(['--help'])"
    )
    done = subprocess.run(
        [tmp_path / "bare" / "bin" / "python", "-c", script, folder, *packages],
        check=False,
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "--pull-requests" in done.stdout


def test_requirements_follow_the_tested_versions():
    assert [item.split(">=")[0] for item in agent_package.requirements()] == list(
        agent_package.NEEDS
    )


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A real server on this computer, as another process reaches it."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "db"))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    service = uvicorn.Server(
        uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=service.run, daemon=True)
    thread.start()
    while not service.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    service.should_exit = True
    thread.join(20)


def test_the_installed_package_joins_with_one_command(live, tmp_path):
    folder = tmp_path / "installed"
    zipfile.ZipFile(agent_package.build(tmp_path / "dist")).extractall(folder)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "claude").symlink_to(Path(__file__).with_name("scripted_cli.py"))
    with httpx.Client(base_url=live) as web:
        made = web.post("/sandboxes", json={"name": "sam", "security": "key"}).json()
        with connect(live.replace("http", "ws") + "/stream") as ws:
            ws.send(
                json.dumps(
                    {
                        "sandbox_id": made["sandbox_id"],
                        "name": "sam",
                        "human": True,
                        "api_key": made["api_key"],
                        "signer": "A" * 43 + "=",
                    }
                )
            )
            headers = {
                "Authorization": json.loads(ws.recv())["authorization"],
                "X-Owner": made["owner"],
            }
            answer = web.post(
                "/connect",
                headers=headers,
                json={"name": "claude", "tool": "claude-code", "can": "tasks"},
            ).json()
            assert answer["packaged"].startswith("costramesh-agent " + live)
            packages = [item for item in sys.path if item.endswith("site-packages")]
            joining = subprocess.Popen(
                [
                    sys.executable,
                    "-S",
                    "-c",
                    (
                        "import sys; sys.path[:0] = sys.argv[1].split(':'); "
                        "import join; join.main(sys.argv[2:])"
                    ),
                    ":".join([str(folder), *packages]),
                    *answer["packaged"].split()[1:],
                ],
                cwd=tmp_path,
                env={
                    "PATH": f"{tools}:{os.environ['PATH']}",
                    "HOME": str(tmp_path / "home"),
                    "PYTHONPATH": str(folder),
                },
                start_new_session=True,
            )
            try:
                for _ in range(200):
                    agents = web.get("/gateway", headers=headers).json()
                    if agents and any(w["online"] for w in agents[0]["workers"]):
                        break
                    time.sleep(0.1)
                else:
                    pytest.fail("The installed agent did not connect.")
            finally:
                os.killpg(joining.pid, signal.SIGKILL)
                joining.wait()
