"""Messages, questions and handoffs between native, Claude Code and Codex agents."""

import pytest
from office_team import control, events, mission, owner, script, start, submit, task
from test_membership import create, key_join
from test_mixed_team import Team

from bridges.runtimes import prompt, report_schema


@pytest.fixture
def room(client):
    return create(client)


@pytest.fixture
def team(client, room):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        yield Team(client, headers)


def message(to, text, **values):
    return {
        "kind": "message",
        "audience": "selected",
        "to": [to],
        "text": text,
        **values,
    }


def test_agents_share_ask_and_review_and_the_history_stays(client, room):
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        team = Team(client, headers)
        with pytest.MonkeyPatch.context() as patch:
            verdict = {
                "action": "review",
                "verdict": "supports",
                "confidence": "high",
                "findings": "The code follows the plan",
            }
            script(patch, {"Tester": [verdict]})
            share_ask_and_review(team)
    # A new connection sees the same agents, messages and answers.
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        history = client.get("/runtime/messages", headers=headers).json()
        texts = [item["text"] for item in history]
        assert texts == ["Use a queue", "Which queue size?", "Use ten"]
        assert history[2]["reply_to"] == history[1]["cursor"]
        assert history[2]["correlation"] == history[1]["correlation"]
        assert [item["author"]["name"] for item in history] == [
            "Claude",
            "Codex",
            "Claude",
        ]
        assert {entry["state"] for item in history for entry in item["recipients"]} == {
            "delivered"
        }
        review = client.get("/runtime/reviews", headers=headers).json()[0]
        assert review["findings"] == "The code follows the plan"


def share_ask_and_review(team):
    client, headers = team.client, team.headers
    task(client, headers, "research", team.claude)
    task(client, headers, "build", team.codex, depends_on=["research"])
    team.assign("research", "build").raise_for_status()
    job = team.claude_worker.claim()
    team.claude_worker.upload(job, "plan.md", b"The plan").raise_for_status()
    team.claude_worker.finish(
        job, summary="Researched", messages=[message(team.codex, "Use a queue")]
    ).raise_for_status()
    team.accept(job["run"])
    build = team.codex_worker.claim()
    assert build["context"]["messages"][0]["text"] == "Use a queue"
    assert build["context"]["messages"][0]["from"]["name"] == "Claude"
    team.codex_worker.on(
        build, "progress", json={"session": "codex-thread"}
    ).raise_for_status()
    asked = {"to": team.claude, "question": "Which queue size?"}
    done = team.codex_worker.finish(build, "ask", "Need a size", ask=asked)
    assert done.raise_for_status().json() == {"state": "ready"}
    assert team.codex_worker.claim() is None
    # The answer is a small read only task with the research that the question is about.
    small = team.claude_worker.claim()
    assert "Which queue size?" in small["context"]["instructions"]
    assert (small["answering"], small["policy"]["access"]) == (True, "read")
    assert small["inputs"] == ["research"]
    assert "ask" not in report_schema(small)["properties"]
    reply = team.claude_worker.finish(small, summary="Use ten").raise_for_status()
    assert reply.json() == {"state": "completed"}
    build = team.codex_worker.claim()
    assert build["session"] == "codex-thread"
    results = {item["task"]: item for item in build["context"]["dependency_results"]}
    assert results[small["task"]]["result"] == "Use ten"
    assert build["context"]["messages"][-1]["text"] == "Use ten"
    team.codex_worker.finish(
        build, summary="Built", reviewers=[team.native]
    ).raise_for_status()
    team.until(lambda: any(item["verdict"] for item in team.get("/runtime/reviews")))
    team.accept(build["run"])
    assert team.get("/runtime/progress")["percent"] == 100


def test_messages_never_start_work(team):
    client, headers = team.client, team.headers
    client.post(
        "/runtime/messages",
        headers=headers,
        json={"key": "m1", "text": "Keep it short", "to": [team.claude]}
        | {"kind": "instruction"},
    ).raise_for_status()
    assert team.claude_worker.claim() is None
    assert team.get("/runtime/runs") == []
    task(client, headers, "build", team.claude)
    start(client, headers, "build", allow_provider=True)
    job = team.claude_worker.claim()
    assert job["context"]["messages"][0]["from"]["type"] == "coordinator"
    assert "Keep it short" in prompt(job, False)
    # An interrupted attempt still has the message.
    team.claude_worker.on(
        job, "stop", json={"key": "stop-key-1", "reason": "Crash"}
    ).raise_for_status()
    assert (
        team.claude_worker.claim()["context"]["messages"][0]["text"] == "Keep it short"
    )


def test_refused_messages_and_questions_keep_the_result(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.claude)
    rid = start(client, headers, "build", allow_provider=True, max_steps=3)
    job = team.claude_worker.claim()
    unknown = {"to": "somebody", "question": "Hello?"}
    team.claude_worker.finish(job, "ask", "Asking", ask=unknown).raise_for_status()
    job = team.claude_worker.claim()
    refused = job["context"]["recent_checkpoints"][-1]
    assert refused["kind"] == "ask_rejected"
    team.claude_worker.finish(
        job, messages=[message("nobody", "Hi"), message(team.codex, "Done")]
    ).raise_for_status()
    run = team.run(rid)
    kinds = [item["kind"] for item in run["checkpoint"]["journal"]]
    assert run["state"] == "verifying" and kinds[-2:] == [
        "message_rejected",
        "message_sent",
    ]


def test_question_without_an_answer_does_not_block_forever(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.codex)
    team.assign("build").raise_for_status()
    job = team.codex_worker.claim()
    asked = {"to": team.claude, "question": "Which size?"}
    team.codex_worker.finish(job, "ask", "Asking", ask=asked).raise_for_status()
    small = team.claude_worker.claim()
    team.claude_worker.finish(small, "blocked", "I do not know").raise_for_status()
    job = team.codex_worker.claim()
    result = job["context"]["dependency_results"][0]["result"]
    assert result == "No answer: I do not know"
    assert events(client, headers, "agent.question.unanswered")


def test_questions_need_a_person_outside_an_authorized_team(team):
    client, headers = team.client, team.headers
    task(client, headers, "build", team.codex)
    start(client, headers, "build", allow_provider=True)
    job = team.codex_worker.claim()
    asked = {"to": team.claude, "question": "Which size?"}
    team.codex_worker.finish(job, "ask", "Asking", ask=asked).raise_for_status()
    assert team.claude_worker.claim() is None
    waiting = next(
        item for item in team.get("/plan/tasks") if item["key"].startswith("answer-")
    )
    start(client, headers, waiting["key"], allow_provider=True)
    small = team.claude_worker.claim()
    team.claude_worker.finish(small, summary="Ten").raise_for_status()
    assert team.codex_worker.claim()["run"] == job["run"]


def test_handoff_moves_the_task_with_its_note(team, monkeypatch):
    client, headers = team.client, team.headers
    seen = script(monkeypatch, {"Tester": [submit("Finished")]})
    task(client, headers, "build", team.claude)
    team.assign("build").raise_for_status()
    job = team.claude_worker.claim()
    note = {"to": team.native, "note": "Half done. The parser remains."}
    team.claude_worker.finish(
        job, "handoff", "Passing on", handoff=note
    ).raise_for_status()
    assert team.run(job["run"])["state"] == "cancelled"
    team.until(lambda: team.latest("build")["state"] == "verifying")
    assert seen["Tester"][0]["messages"][0]["kind"] == "handoff"
    # Outside a team, a person decides.
    task(client, headers, "more", team.claude)
    rid = start(client, headers, "more", allow_provider=True)
    job = team.claude_worker.claim()
    team.claude_worker.finish(
        job, "handoff", "Passing on", handoff=note
    ).raise_for_status()
    run = team.run(rid)
    assert run["state"] == "failed" and "Tester" in run["checkpoint"]["reason"]


def test_native_agent_asks_an_external_teammate(team, monkeypatch):
    client, headers = team.client, team.headers
    ask = {"action": "ask_agent", "to": team.codex, "question": "Which port?"}
    seen = script(monkeypatch, {"Tester": [ask, submit("Uses 8080")]})
    task(client, headers, "notes", team.native)
    rid = team.assign("notes").raise_for_status().json()[0]["id"]
    team.until(lambda: team.run(rid)["step_count"] == 1)
    small = None

    def claimed():
        nonlocal small
        small = small or team.codex_worker.claim()
        return small

    team.until(claimed)
    team.codex_worker.finish(small, summary="8080").raise_for_status()
    team.until(lambda: team.run(rid)["state"] == "verifying")
    assert seen["Tester"][1]["dependency_results"][0]["result"] == "8080"
    assert control(client, headers, rid, "accept").status_code == 200
