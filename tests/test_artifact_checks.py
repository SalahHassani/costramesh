"""Verify immutable artifact receipts and a fenced route to human acceptance."""

import json
import time
from pathlib import Path

from test_agent_runtime import register_task, wait_state
from test_membership import create, key_join
from test_planning import spec

from agents import execution_profiles, model_adapters


def check_state(client, headers, check, expected):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        entry = next(
            item
            for item in client.get("/runtime/checks", headers=headers).json()
            if item["id"] == check
        )
        if entry["state"] not in ("queued", "running"):
            assert entry["state"] == expected
            return entry
        time.sleep(0.06)
    raise AssertionError("The scheduled check did not reach a terminal state.")


def test_required_python_artifact_check_before_acceptance(client, monkeypatch):
    room = create(client)

    def model(*args):
        return model_adapters.Completion(
            json.dumps(
                {
                    "action": "submit",
                    "summary": "The example is ready for syntax verification.",
                }
            ),
            0,
            0,
        )

    monkeypatch.setattr(model_adapters, "complete", model)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        client.put(
            "/plan/mission",
            headers=headers,
            json={
                "revision": 0,
                "objective": "Verify a Python artifact",
            },
        ).raise_for_status()
        agent = register_task(client, headers)
        attachment = (
            client.post(
                "/files",
                headers={**headers, "X-Filename": "example.py"},
                content=(
                    b"raise RuntimeError('This statement is parsed but never executed.')\n"
                ),
            )
            .raise_for_status()
            .json()
        )
        required = {"file": attachment["id"], "version": 1, "profile": "python-syntax"}
        client.put(
            "/plan/tasks",
            headers=headers,
            json=spec(
                "notes",
                revision=1,
                assignee=agent["id"],
                file_checks=[required],
            ),
        ).raise_for_status()
        run = (
            client.post(
                "/runtime/runs",
                headers=headers,
                json={
                    "key": "verify",
                    "task": "notes",
                },
            )
            .raise_for_status()
            .json()
        )
        state = wait_state(client, headers, run["id"], "verifying")
        path = f"/runtime/runs/{run['id']}/control"
        control = {"action": "accept", "version": state["version"]}
        assert client.post(path, headers=headers, json=control).status_code == 409
        request = {"key": "check", "task": "notes", **required}
        check = (
            client.post("/runtime/checks", headers=headers, json=request)
            .raise_for_status()
            .json()
        )
        assert (
            client.post("/runtime/checks", headers=headers, json=request)
            .raise_for_status()
            .json()["id"]
            == check["id"]
        )
        assert (
            check_state(client, headers, check["id"], "passed")["result"]["passed"]
            is True
        )
        accepted = (
            client.post(path, headers=headers, json=control).raise_for_status().json()
        )
        assert accepted["checkpoint"]["artifact_checks"] == [check["id"]]
        assert accepted["state"] == "completed"


def test_toolchain_command_is_fixed_to_an_isolated_artifact(tmp_path):
    profile = execution_profiles.PROFILES["typescript-check"]
    image = "sha256:" + "a" * 64
    args = execution_profiles.command(
        "/usr/bin/podman", image, profile, Path(tmp_path), "synthetic-check"
    )
    assert "--network=none" in args
    assert "--read-only" in args
    assert "--cap-drop=ALL" in args
    assert "--pull=never" in args
    assert "--memory=256m" in args
    assert "--pids-limit=32" in args
    assert args[args.index("--entrypoint") + 1] == "tsc"
    assert args[-1] == "/input/artifact.ts"
    assert sum(value.endswith("destination=/input,readonly") for value in args) == 1
