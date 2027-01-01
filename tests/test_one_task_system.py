"""One vocabulary for where a task stands, and one way from the chat board into the mission."""

import office_team as team
import pytest
from test_control_room import desk, get, waiting  # noqa: F401

import server
from missions import stages, tasks


@pytest.mark.parametrize(
    "status, run, accepted, ready, stage",
    [
        ("waiting", None, None, True, "waiting"),
        ("waiting", None, None, False, "waits"),
        ("running", "running", None, True, "running"),
        ("blocked", "waiting_for_human", None, True, "review"),
        ("running", "verifying", None, True, "review"),
        ("blocked", "paused", None, True, "blocked"),
        ("failed", "failed", None, True, "failed"),
        ("completed", "completed", None, True, "unaccepted"),
        ("completed", "completed", "Owner", True, "accepted"),
        ("cancelled", "cancelled", None, True, "cancelled"),
    ],
)
def test_every_state_has_one_stage(status, run, accepted, ready, stage):
    assert stages.of_mission(status, run, accepted, ready) == stage
    assert stage in stages.LABELS


def board(desk, action, value="", item=None):  # noqa: F811
    _client, _, room = desk
    with server.store.connect() as db:
        rid = db.execute(
            "select id from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()[0]
        command = tasks.Command(
            action=action,
            key=f"{action}-{value}",
            value=value,
            **({"id": item[0], "revision": item[1]} if item else {}),
        )
        tid, _changed = tasks.apply(db, rid, "Owner", command)
        row = db.execute(
            "select body from tasks where room=%s and id=%s", (rid, tid)
        ).fetchone()[0]
    return tid, row["revision"]


def test_the_page_and_the_board_agree_and_dependencies_show(desk):  # noqa: F811
    client, headers, _ = desk
    aid = team.agent(client, headers, "Ada")
    team.task(client, headers, "one", aid)
    team.task(client, headers, "two", aid, depends_on=["one"])
    rows = client.get("/plan/tasks", headers=headers).json()
    assert {row["key"]: row["stage"] for row in rows} == {
        "one": "waiting",
        "two": "waits",
    }
    shown = get(desk, "/overview")["tasks"]
    assert [row["stage"] for row in shown] == [row["stage"] for row in rows]


def test_a_task_of_the_chat_board_moves_into_the_mission(desk):  # noqa: F811
    client, headers, _ = desk
    item = board(desk, "create", "Write the notes")
    [listed] = client.get("/tasks", headers=headers).json()
    assert listed["stage"] == "waiting"
    body = {
        "key": "notes",
        "title": "Write the notes",
        "instructions": "Write the notes",
        "criteria": "A person accepts them",
    }
    path = f"/plan/tasks?from_board={item[0]}&from_revision="
    stale = client.put(path + "9", headers=headers, json=body)
    assert stale.status_code == 409
    assert not client.get("/plan/tasks", headers=headers).json()
    client.put(path + str(item[1]), headers=headers, json=body).raise_for_status()
    [listed] = client.get("/tasks", headers=headers).json()
    assert listed["status"] == "cancelled" and "notes" in listed["note"]
    assert [
        row["key"] for row in client.get("/plan/tasks", headers=headers).json()
    ] == ["notes"]
    again = client.put(
        path + str(listed["revision"]), headers=headers, json={**body, "key": "two"}
    )
    assert again.status_code == 409


def test_a_board_result_waits_in_the_inbox_and_its_acceptance_is_kept(desk):  # noqa: F811
    item = board(desk, "create", "Check the port")
    item = board(desk, "claim", item=item)
    board(desk, "submit", "The port is 80.", item=item)
    [found] = waiting(desk, "board")
    assert (found["title"], found["who"]) == ("Check the port", "Owner")
    assert found["why"] == "The port is 80."
