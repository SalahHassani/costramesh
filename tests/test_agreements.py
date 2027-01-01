"""Agents agree, split and hand in together (M123)."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from test_mcp_http import call, room  # noqa: F401


def test_two_changes_at_once_one_wins(room):  # noqa: F811
    client, _made, _headers, key = room
    one, two = key("claude"), key("cursor")
    made = call(client, one, "propose_agreement", topic="api", text="v1")
    call(client, two, "agree", agreement_id=made["id"], revision=1)

    def change(who, text):
        try:
            return call(
                client,
                who,
                "change_agreement",
                agreement_id=made["id"],
                revision=1,
                text=text,
            )["text"]
        except ValueError as error:
            return "lost: " + str(error)

    with ThreadPoolExecutor(2) as pool:
        got = sorted(pool.map(change, (one, two), ("from one", "from two")))
    now = call(client, one, "agreements")
    now = now if isinstance(now, dict) else now[0]
    assert now["revision"] == 2 and len(now["agreed"]) == 1
    # The one that lost was told the text that won.
    assert sum(g.startswith("lost") for g in got) == 1
    assert all(now["text"] in g for g in got)


def test_a_suggestion_gives_no_right_to_work(room):  # noqa: F811
    client, _made, headers, key = room
    one, watch = key("claude"), key("viewer", "observer")
    call(client, one, "suggest_tasks", items=[
        {"title": "Write it", "doer": "claude", "role": "builder"},
        {"title": "Never", "doer": "claude"},
    ])  # fmt: skip
    assert client.get("/tasks", headers=headers).json() == []
    with pytest.raises(ValueError):
        call(client, watch, "suggest_tasks", items=[{"title": "x"}])
    entry = client.get("/suggestions", headers=headers).json()[0]
    client.post(
        f"/suggestions/{entry['id']}", json={"accept": [0]}, headers=headers
    ).raise_for_status()
    [task] = client.get("/tasks", headers=headers).json()
    assert task["title"] == "builder: Write it" and task["status"] == "offered"


def test_accepting_names_exact_versions(room):  # noqa: F811
    client, _made, headers, key = room
    one = key("claude")
    call(client, one, "suggest_tasks", items=[{"title": "Notice", "doer": "claude"}])
    client.post("/suggestions/1", json={"accept": [0]}, headers=headers)
    [task] = client.get("/tasks", headers=headers).json()
    call(client, one, "change_task", action="accept", task_id=task["id"], revision=2)
    file = call(client, one, "upload_file", name="notice.txt", text="Saturday")
    call(
        client, one, "hand_in", task_id=task["id"], revision=3, summary="Done",
        files=[{"id": file["id"], "version": 1}],
        checks=[{"name": "read it twice", "result": "passed"}],
    )  # fmt: skip
    call(client, one, "upload_file", name="notice.txt", text="Sunday", base=1)
    [task] = client.get("/tasks", headers=headers).json()
    assert task["status"] == "review" and "approve" in task["actions"]
    assert [f["version"] for f in task["hand_in"]["files"]] == [1]
