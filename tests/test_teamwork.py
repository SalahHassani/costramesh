"""Structured questions, delegation through the task graph and independent review."""

import office_team as team
import pytest
from office_team import WORK, submit
from test_agent_runtime import wait_state
from test_membership import create

LEAD = [*WORK, "task.delegate"]
JUDGE = [*WORK, "task.review"]


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        yield client, team.owner(ws, room)


def subtask(key, assignee, **values):
    return {
        "key": key,
        "title": key,
        "instructions": f"Check {key}",
        "criteria": "Checked",
        "assignee": assignee,
        **values,
    }


def delegate(*tasks, **values):
    return {"action": "delegate", "rationale": "Split it", "tasks": tasks, **values}


def test_question_is_structured_and_does_not_block_other_work(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers)
    ada = team.agent(client, headers, "Ada")
    ben = team.agent(client, headers, "Ben")
    team.task(client, headers, "ask", ada)
    team.task(client, headers, "other", ben)
    question = {
        "action": "question",
        "question": "Which audience?",
        "why": "Tone",
        "assumptions": ["Contributors"],
        "urgent": True,
        "if_unanswered": "I will write for contributors.",
    }
    seen = team.script(monkeypatch, {"Ada": [question, submit()], "Ben": [submit()]})
    rid = team.start(client, headers, "ask")
    wait_state(client, headers, rid, "waiting_for_human")
    wait_state(client, headers, team.start(client, headers, "other"), "verifying")
    [entry] = client.get("/plan/questions", headers=headers).json()
    assert entry["agent"] == ada and entry["task"] == "ask" and entry["urgent"]
    client.post(
        f"/plan/questions/{entry['id']}", headers=headers, json={"answer": "Users"}
    ).raise_for_status()
    wait_state(client, headers, rid, "verifying")
    assert seen["Ada"][1]["recent_checkpoints"][-1]["text"] == "Users"


def test_automatic_delegation_runs_and_returns_results(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers, mode="automatic")
    ada = team.agent(client, headers, "Ada", LEAD)
    ben = team.agent(client, headers, "Ben")
    team.task(client, headers, "sources", ada)
    seen = team.script(
        monkeypatch,
        {
            "Ada": [delegate(subtask("source-b", ben)), submit()],
            "Ben": [submit("Source B holds.")],
        },
    )
    rid = team.start(client, headers, "sources")
    for _ in range(100):
        runs = client.get("/runtime/runs", headers=headers).json()
        if len(runs) == 2:
            break
        import time

        time.sleep(0.05)
    child = next(run["id"] for run in runs if run["task"] == "source-b")
    wait_state(client, headers, child, "verifying")
    assert len(seen["Ada"]) == 1
    team.control(client, headers, child, "accept").raise_for_status()
    wait_state(client, headers, rid, "verifying")
    [given] = seen["Ada"][1]["dependency_results"]
    assert (given["task"], given["result"]) == ("source-b", "Source B holds.")
    assert (given["review"], given["truncated"]) == ("accepted", False)


@pytest.mark.parametrize("decision", ["accept", "reject"])
def test_hybrid_delegation_waits_for_a_coordinator(desk, monkeypatch, decision):
    client, headers = desk
    team.mission(client, headers, mode="hybrid")
    ada = team.agent(client, headers, "Ada", LEAD)
    ben = team.agent(client, headers, "Ben")
    team.task(client, headers, "sources", ada)
    team.script(
        monkeypatch,
        {
            "Ada": [delegate(subtask("source-b", ben)), submit()],
            "Ben": [submit("Checked")],
        },
    )
    rid = team.start(client, headers, "sources")
    wait_state(client, headers, rid, "waiting_for_human")
    [item] = client.get("/runtime/delegations", headers=headers).json()
    assert item["state"] == "pending"
    states = {
        a["name"]: a["status"] for a in client.get("/agents", headers=headers).json()
    }
    assert states == {"Ada": "waiting", "Ben": "available"}
    assert len(client.get("/plan/tasks", headers=headers).json()) == 1
    path = f"/runtime/delegations/{item['id']}"
    client.post(path, headers=headers, json={"action": decision}).raise_for_status()
    assert (
        client.post(path, headers=headers, json={"action": decision}).status_code == 409
    )
    if decision == "accept":
        runs = client.get("/runtime/runs", headers=headers).json()
        child = next(run["id"] for run in runs if run["task"] == "source-b")
        wait_state(client, headers, child, "verifying")
        team.control(client, headers, child, "accept").raise_for_status()
    wait_state(client, headers, rid, "verifying")


def test_invalid_delegations_are_refused(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers, mode="automatic")
    ada = team.agent(client, headers, "Ada", LEAD)
    ben = team.agent(client, headers, "Ben", capabilities=["python"])
    team.task(client, headers, "sources", ada)
    ghost = "00000000-0000-4000-8000-000000000000"
    bad = [
        delegate(subtask("a", ghost)),
        delegate(subtask("a", ada)),
        delegate(subtask("a", ben, capabilities=["java"])),
        delegate(subtask("a", ben, depends_on=["sources"])),
        delegate(
            subtask("a", ben, depends_on=["b"]), subtask("b", ben, depends_on=["a"])
        ),
        delegate(subtask("sources", ben)),
        delegate(subtask("a", ben, title="sources", instructions="Do work")),
    ]
    team.script(monkeypatch, {"Ada": [*bad, submit()]})
    run = wait_state(
        client,
        headers,
        team.start(client, headers, "sources", max_steps=9),
        "verifying",
    )
    journal = run["checkpoint"]["journal"]
    assert [item["kind"] for item in journal] == ["delegate_rejected"] * 7
    assert len(client.get("/plan/tasks", headers=headers).json()) == 1


def test_disputed_review_needs_a_human_decision(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers)
    ada = team.agent(client, headers, "Ada", JUDGE)
    ben = team.agent(client, headers, "Ben", JUDGE)
    team.task(client, headers, "claim", ada)
    dispute = {
        "action": "review",
        "verdict": "disputes",
        "confidence": "high",
        "findings": "The source says otherwise.",
        "disagreements": ["Date"],
    }
    seen = team.script(monkeypatch, {"Ada": [submit("It is 2024.")], "Ben": [dispute]})
    rid = team.start(client, headers, "claim")
    wait_state(client, headers, rid, "verifying")

    def ask(reviewer):
        return client.post(
            "/runtime/reviews", headers=headers, json={"run": rid, "reviewer": reviewer}
        )

    assert ask(ada).status_code == 422
    review = ask(ben).raise_for_status().json()
    wait_state(client, headers, review["run"], "completed")
    assert seen["Ben"][0]["review"]["claim"] == "It is 2024."
    assert team.control(client, headers, rid, "accept").status_code == 409
    [entry] = client.get("/runtime/reviews", headers=headers).json()
    assert entry["verdict"] == "disputes" and entry["same_owner"]
    client.post(
        f"/runtime/reviews/{review['id']}/resolve",
        headers=headers,
        json={"resolution": "overruled", "note": "The date is confirmed."},
    ).raise_for_status()
    team.control(client, headers, rid, "accept").raise_for_status()


def test_agent_requests_review_before_submitting(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers, mode="automatic")
    ada = team.agent(client, headers, "Ada")
    ben = team.agent(client, headers, "Ben", JUDGE)
    team.task(client, headers, "claim", ada)
    ask = {"action": "request_review", "reviewer": ben, "claim": "It holds."}
    verdict = {
        "action": "review",
        "verdict": "supports",
        "confidence": "low",
        "findings": "Fine",
    }
    seen = team.script(monkeypatch, {"Ada": [ask, submit()], "Ben": [verdict]})
    rid = team.start(client, headers, "claim")
    wait_state(client, headers, rid, "verifying")
    assert seen["Ada"][1]["dependency_results"][0]["result"] == "supports: Fine"
    team.control(client, headers, rid, "accept").raise_for_status()


def test_blocked_task_can_be_edited_and_run_again(desk, monkeypatch):
    client, headers = desk
    team.mission(client, headers)
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada)
    team.script(monkeypatch, {"Ada": [{"action": "blocked", "reason": "Unclear"}]})
    wait_state(client, headers, team.start(client, headers, "notes"), "failed")
    [task] = client.get("/plan/tasks", headers=headers).json()
    team.task(client, headers, "notes", ada, revision=task["revision"])
    [task] = client.get("/plan/tasks", headers=headers).json()
    assert task["status"] == "waiting"
