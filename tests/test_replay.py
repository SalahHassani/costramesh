"""A mission read back from its records, and failures that leave those records whole."""

import time

import faults
import office_team as team
import pytest
from office_team import submit
from test_agent_runtime import wait_state
from test_tool_runtime import call, desk, grant  # noqa: F401

import server
from agents import agent_runtime
from missions import replay


def told(client, headers, revision=1, **query):
    answer = client.get(
        f"/office/missions/{revision}/replay", headers=headers, params=query
    )
    return answer.raise_for_status().json()


def ended(client, headers, run):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        record = client.get(f"/runtime/runs/{run}", headers=headers).json()
        if record["state"] in ("failed", "indeterminate", "verifying", "paused"):
            return record["state"]
        time.sleep(0.05)
    pytest.fail("The run did not settle.")


def test_a_mission_reads_back_in_order_and_reading_changes_nothing(desk, monkeypatch):  # noqa: F811
    client, headers, _ada = desk
    calls = team.script(monkeypatch, {"Ada": [submit("Notes are written")]})
    rid = team.start(client, headers, "notes")
    wait_state(client, headers, rid, "verifying")
    first = told(client, headers)
    kinds = [event["kind"] for event in first["events"]]
    assert kinds.index("agent.run.ready") < kinds.index("agent.run.verifying")
    [run] = first["runs"]
    assert (run["id"], run["state"]) == (rid, "verifying")
    assert run["task_revision"] and run["agent_revision"]
    assert run["attempts"] and not first["failures"]
    assert first["inconsistencies"] == []
    assert told(client, headers) == first and len(calls["Ada"]) == 1
    later = told(client, headers, after=first["events"][1]["cursor"])
    assert later["events"] == first["events"][2:]
    missing = client.get("/office/missions/9/replay", headers=headers)
    assert missing.status_code == 404


@pytest.mark.parametrize("fault", ["model timeout", "provider unavailable"])
def test_a_model_that_fails_leaves_a_reason_and_whole_records(
    desk,  # noqa: F811
    monkeypatch,
    fault,
):
    client, headers, _ada = desk
    team.script(monkeypatch, {"Ada": [submit()]})
    hits = faults.model(monkeypatch, fault)
    rid = team.start(client, headers, "notes")
    state = ended(client, headers, rid)
    found = told(client, headers)
    assert hits and found["inconsistencies"] == []
    if state == "verifying":
        # Another attempt or model got through. The lost one stays on the record.
        assert len(found["runs"][0]["attempts"]) > 1
    else:
        [why] = found["failures"]
        assert why["state"] == state and why["reason"]
    with server.store.owner() as db:
        assert replay.check(db, db.execute("select id from rooms").fetchone()[0]) == []


def test_a_database_that_drops_while_a_step_is_saved_does_not_repeat_it(
    desk,  # noqa: F811
    monkeypatch,
):
    client, headers, _ada = desk
    calls = team.script(monkeypatch, {"Ada": [submit()]})
    hits = faults.fail(monkeypatch, agent_runtime, "claim", "database gone", times=3)
    rid = team.start(client, headers, "notes")
    wait_state(client, headers, rid, "verifying")
    assert len(hits) == 3 and len(calls["Ada"]) == 1
    assert told(client, headers)["inconsistencies"] == []


def test_a_lost_tool_connection_shows_in_the_replay_and_is_not_repeated(
    desk,  # noqa: F811
    monkeypatch,
):
    client, headers, ada = desk
    faults.tool(monkeypatch, "test.remote")
    grant(client, headers, "test.remote", ada).raise_for_status()
    team.script(monkeypatch, {"Ada": [call("test.remote"), submit()]})
    rid = team.start(client, headers, "notes", connected_tools=["test.remote"])
    wait_state(client, headers, rid, "waiting_for_tool")
    team.control(client, headers, rid, "approve_tool").raise_for_status()
    wait_state(client, headers, rid, "verifying")
    found = told(client, headers)
    [action] = found["actions"]
    assert action["state"] == "indeterminate" and action["approver"] == "Owner"
    assert [one["state"] for one in found["failures"]] == ["indeterminate"]
    # Reading it again starts nothing.
    told(client, headers)
    receipts = client.get("/tools/executions", headers=headers).json()
    assert [one["attempts"] for one in receipts] == [1]
    assert found["inconsistencies"] == []


def test_records_that_disagree_are_named(desk, monkeypatch):  # noqa: F811
    client, headers, _ada = desk
    team.script(monkeypatch, {"Ada": [submit()]})
    rid = team.start(client, headers, "notes")
    wait_state(client, headers, rid, "verifying")
    with server.store.owner() as db:
        # What no route of the server can do.
        db.execute("update agent_runs set state='completed' where id=%s", (rid,))
    [finding] = told(client, headers)["inconsistencies"]
    assert "history ends at verifying" in finding
