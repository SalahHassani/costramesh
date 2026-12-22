"""Mission-wide stop, human mission acceptance and content-free operational state."""

import json
import time

import office_team as team
from office_team import submit
from test_agent_runtime import wait_state
from test_membership import create


def test_stop_state_and_acceptance(client, monkeypatch):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        team.mission(client, headers)
        ada = team.agent(client, headers, "Ada")
        team.task(client, headers, "notes", ada, instructions="SECRET-MARKER")
        seen = team.script(monkeypatch, {"Ada": [submit()]})

        def stop(value):
            client.put(
                "/operations/stop", headers=headers, json={"halted": value}
            ).raise_for_status()

        def accept():
            return client.post(
                "/operations/accept", headers=headers, json={"revision": 1}
            ).status_code

        stop(True)
        rid = team.start(client, headers, "notes")
        time.sleep(1.5)
        assert seen["Ada"] == []
        state = client.get("/operations/state", headers=headers).json()
        assert state["halted"] and state["agent_runs"] == {"ready": 1}
        assert "SECRET-MARKER" not in json.dumps(state)
        stop(False)
        wait_state(client, headers, rid, "verifying")
        assert accept() == 409
        team.control(client, headers, rid, "accept").raise_for_status()
        assert not client.get("/operations/state", headers=headers).json()[
            "mission_accepted"
        ]
        assert accept() == 200
        assert client.get("/operations/state", headers=headers).json()[
            "mission_accepted"
        ]
        team.task(client, headers, "more", ada)
        assert not client.get("/operations/state", headers=headers).json()[
            "mission_accepted"
        ]
