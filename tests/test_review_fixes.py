"""What the review of M109 to M112 found, each fault with the case that showed it."""

import json
import time
from uuid import uuid4

import office_team as team
import pytest
from test_control_room import desk, get, waiting  # noqa: F401
from test_reliable_calls import answering, ollama

import server
from agents import agent_runtime, diagnosis, model_adapters
from knowledge import context_builder


def local(client, headers, **profile):
    """An agent on a local model. The model itself is scripted by each test."""
    values = {"provider": "ollama", "model": "small", **profile}
    return team.agent(client, headers, "Lu", **values)


def ended(client, headers, rid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        run = client.get(f"/runtime/runs/{rid}", headers=headers).json()
        if run["state"] not in ("ready", "running"):
            return run
        time.sleep(0.05)
    pytest.fail("The run did not end: " + run["state"])


def test_evidence_that_was_cited_outlasts_what_only_shares_words(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    cited = str(uuid4())

    def search(db, room, actor, words, most, shared_only):
        ids = [cited] if words == cited else [str(uuid4()) for _ in range(most)]
        return [
            {
                "id": one,
                "version": 1,
                "title": "Note",
                "kind": "fact",
                "details": {},
                "content": "c" * 900,
            }
            for one in ids
        ]

    monkeypatch.setattr(agent_runtime.knowledge, "search", search)
    monkeypatch.setattr(agent_runtime, "referenced_evidence", lambda *_: [cited])
    # Room for the instructions and for some of the evidence, not for all of it.
    sizes = []
    fit = agent_runtime.limits.fit

    def tight(payload, measure, most):
        sizes.append(measure())
        return fit(payload, measure, sizes[0] - 2500)

    monkeypatch.setattr(agent_runtime.limits, "fit", tight)
    question = {"action": "question", "question": "Which?"}
    seen = team.script(monkeypatch, {"Lu": [question]})
    aid = local(client, headers)
    team.task(client, headers, "one", aid)
    ended(client, headers, team.start(client, headers, "one", allow_provider=True))
    packet = seen["Lu"][0]
    shown = [item["id"] for item in packet["shared_evidence"]]
    assert cited in shown and 0 < len(shown) < 5 and packet["left_out"]
    with server.store.connect() as db:
        [route] = db.execute("select route from agent_run_steps").fetchone()
    assert [item["id"] for item in route["evidence"]] == shown


def test_a_task_over_the_window_fails_with_both_sizes_and_sends_nothing(
    desk,  # noqa: F811
    monkeypatch,
):
    client, headers, _ = desk
    monkeypatch.setenv("MESH_OLLAMA_CONTEXT", "2048")
    seen = team.script(monkeypatch, {"Lu": [{"action": "question", "question": "?"}]})
    aid = local(client, headers)
    team.task(client, headers, "one", aid, instructions="Keep this. " * 500)
    rid = team.start(client, headers, "one", allow_provider=True)
    run = ended(client, headers, rid)
    assert run["state"] == "failed" and "the model takes" in run["checkpoint"]["reason"]
    assert not seen["Lu"]


def limited(client, headers):
    client.put(
        "/usage/limits", headers=headers, json={"scope": "mission", "tokens": 90_000}
    ).raise_for_status()


def test_an_unknown_outcome_keeps_its_hold_on_the_mission_budget(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    limited(client, headers)

    def lost(*_):
        raise model_adapters.UnknownOutcome

    monkeypatch.setattr(model_adapters, "complete", lost)
    aid = local(client, headers)
    team.task(client, headers, "one", aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    assert ended(client, headers, rid)["state"] == "indeterminate"
    with server.store.connect() as db:
        found = db.execute("select state,reserved_tokens from usage_records").fetchone()
    assert found[0] == "held" and found[1] > 0


def test_a_run_says_how_many_attempts_gave_no_count(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    action = json.dumps({"action": "question", "question": "Which?"})
    reply = ollama(action)
    del reply["prompt_eval_count"]
    answering(monkeypatch, reply)
    aid = local(client, headers)
    team.task(client, headers, "one", aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    run = ended(client, headers, rid)
    assert run["state"] == "waiting_for_human"
    assert run["usage"] == {"unreported": 1}
    assert client.get("/usage", headers=headers).json()["charged_tokens"] > 0


class Rows:
    """The two reads of a chat context: the messages, and the role in the mission."""

    def __init__(self, texts):
        self.texts = texts

    def execute(self, query, _values):
        self.found = self.texts if "conversation_messages" in query else []
        return self

    def fetchall(self):
        return self.found

    def fetchone(self):
        return None


@pytest.mark.parametrize("letter", ["o", "م"])
def test_a_long_chat_with_a_local_model_still_gets_a_reply(monkeypatch, letter):
    rows = [("newest " + letter * 500, "person")]
    rows += [(f"{n} " + letter * 3000, "person") for n in range(20)]
    notes = [
        {
            "id": n,
            "version": 1,
            "title": "Note",
            "kind": "fact",
            "details": {},
            "content": f"{n}" + letter * 900,
        }
        for n in range(4)
    ]
    monkeypatch.setattr(context_builder.knowledge, "search", lambda *a, **k: notes)
    config = {
        "provider": "ollama",
        "model": "small",
        "max_output_tokens": 4096,
        "permissions": ["knowledge.read"],
        "instructions": "Keep to the facts.",
        "rules": "",
    }
    context = context_builder.build(Rows(rows), 1, None, "Owner", None, config)
    assert context.allowance(0) <= (8192 - 4096) * 3
    assert context.messages[-1]["content"] == rows[0][0]
    assert "Keep to the facts." in context.system and "left out" in context.system
    told = "\n".join(item["content"] for item in context.messages)
    assert all(f"{item['id']} version" in told for item in context.evidence)


def test_work_of_unknown_cost_needs_a_person_on_every_page(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    client.put(
        "/usage/policy", headers=headers, json={"unknown_cost": "approve"}
    ).raise_for_status()
    aid = team.agent(client, headers, "Ada", provider="openai", model="unpriced")
    client.put(
        f"/agents/{aid}/credential", headers={**headers, "X-Provider-Key": "synthetic"}
    ).raise_for_status()
    team.task(client, headers, "one", aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    assert ended(client, headers, rid)["state"] == "paused"
    assert waiting(desk, "cost")
    [row] = client.get("/plan/tasks", headers=headers).json()
    assert row["stage"] == "review"
    assert get(desk, "/overview")["status"]["blocked"] == 0


@pytest.mark.parametrize(
    "status, state", [("429", "unavailable"), ("401", "misconfigured")]
)
def test_a_refusal_counts_until_its_cause_was_changed(
    desk,  # noqa: F811
    monkeypatch,
    status,
    state,
):
    client, headers, _ = desk

    def refuse(*_):
        raise model_adapters.Rejected(status)

    monkeypatch.setattr(model_adapters, "complete", refuse)
    aid = team.agent(client, headers, "Ada", provider="openai", model="m")

    def save(key):
        client.put(
            f"/agents/{aid}/credential", headers={**headers, "X-Provider-Key": key}
        ).raise_for_status()

    save("synthetic-one")
    team.task(client, headers, "one", aid)
    rid = team.start(client, headers, "one", allow_provider=True)
    ended(client, headers, rid)
    with server.store.connect() as db:
        room = db.execute("select id from rooms").fetchone()[0]

    def check():
        with server.store.connect() as db:
            return diagnosis.diagnose(db, room, aid)["state"]

    assert check() == state
    save("synthetic-two")
    assert check() == "ready", "A new key has not been refused yet."


def test_an_approved_board_result_is_in_the_history(client):
    from test_membership import create

    room = create(client)
    with client.websocket_connect("/stream") as ws:
        ws.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": "Owner",
                "api_key": room["api_key"],
                "human": True,
                "capabilities": ["tasks"],
            }
        )
        headers = {"Authorization": ws.receive_json()["authorization"]}
        item: dict = {}
        for action, value in (
            ("create", "Check the port"),
            ("claim", ""),
            ("submit", "80"),
            ("approve", ""),
        ):
            ws.send_json(
                {
                    "action": action,
                    "value": value,
                    "id": item.get("id", ""),
                    "revision": item.get("revision", 0),
                    "key": action,
                }
            )
            while (answer := ws.receive_json()).get("type") not in ("ack", "error"):
                pass
            assert answer["type"] == "ack", answer
            [item] = client.get("/tasks", headers=headers).json()
        found = client.get("/office/decisions", headers=headers).json()
        [done] = [one for one in found if one["kind"] == "task.approve"]
        assert (done["about"], done["by"]) == ("Check the port", "Owner")


def test_a_recorded_mission_says_the_stage_of_its_tasks(desk):  # noqa: F811
    client, headers, _ = desk
    aid = team.agent(client, headers, "Ada")
    team.task(client, headers, "one", aid)
    found = get(desk, "/missions/1")
    assert [task["stage"] for task in found["tasks"]] == ["waiting"]
