"""Work that moves, merges and is judged: nothing counts because an agent says so."""

# ruff: noqa: F811

import hashlib
import json

import pytest
from gateway_worker import WORK, connect
from office_team import (
    agent,
    control,
    events,
    mission,
    owner,
    script,
    start,
    submit,
    task,
)
from old_schema import back_to
from test_agent_runtime import wait_state
from test_collaboration import automatic
from test_membership import create, key_join
from test_mixed_team import team  # noqa: F401
from test_workspaces import (  # noqa: F401
    call,
    desk,
    detail,
    open_workspace,
    review,
    run_agent,
)

import server
from missions import contracts
from missions.review_records import supporters


def checked(**results):
    return {
        "verdict": "supports",
        "confidence": "medium",
        "checks": [
            {"id": key, "result": value, "how": "Read it" if value != "met?" else ""}
            for key, value in results.items()
        ],
    }


def submitted(team, content=b"{}", name="data.json", **contract):
    """A result of Claude that waits, with a contract."""
    task(
        team.client,
        team.headers,
        "build",
        team.claude,
        contract=contract or None,
        reviews=0,
    )
    rid = start(team.client, team.headers, "build", allow_provider=True)
    job = team.claude_worker.claim()
    team.claude_worker.upload(job, name, content).raise_for_status()
    team.claude_worker.finish(job).raise_for_status()
    return rid


def ask(team, rid):
    made = team.client.post(
        "/runtime/reviews",
        headers=team.headers,
        json={"run": rid, "reviewer": team.codex},
    )
    return made.raise_for_status().json()


def judge(team, rid, verdict, **values):
    ask(team, rid)
    job = team.codex_worker.claim()
    team.codex_worker.finish(job, verdict=verdict, **values).raise_for_status()
    return team.get(f"/runtime/reviews?run={rid}")[0]


# Handing work over


def test_a_handover_has_all_that_the_next_agent_needs(team):
    with server.store.owner() as db:
        db.execute(
            """update agents set config=jsonb_set(config,'{permissions}',
            config->'permissions'||'["memory.keep"]') where id=%s""",
            (team.claude,),
        )
    team.client.put(
        "/plan/mission",
        headers=team.headers,
        json={
            "revision": 1,
            "objective": "Prepare the notes",
            "constraints": "No new libraries",
            "mode": "hybrid",
        },
    ).raise_for_status()
    task(
        team.client,
        team.headers,
        "build",
        team.claude,
        contract={"output": "A parser", "conditions": ["It reads empty files"]},
    )
    team.assign("build", agents=[team.claude, team.codex]).raise_for_status()
    job = team.claude_worker.claim()
    team.claude_worker.finish(
        job,
        "handoff",
        handoff={"to": team.codex, "note": "Yours", "done": "The format is known"},
        share=[{"category": "issue", "title": "Dates", "content": "Two date formats"}],
    ).raise_for_status()
    full = team.latest("build")["checkpoint"]["handover"]
    assert full["goal"]["constraints"] == "No new libraries"
    assert full["goal"]["expected"] == "A parser"
    assert "It reads empty files" in full["goal"]["requirements"]
    assert full["goal"]["proof"] == ["conditions"]
    assert full["not_said"] == ["remaining", "warnings"]
    given = team.codex_worker.claim()["context"]
    # The next agent has the goal once, with its task.
    assert "goal" not in given["handover"] and given["constraints"]
    assert given["handover"]["memory"][0]["title"] == "Dates"
    (noted,) = events(team.client, team.headers, "agent.handover")
    text = json.dumps(full, sort_keys=True).encode()
    assert noted["payload"]["sha256"] == hashlib.sha256(text).hexdigest()
    assert noted["payload"]["not_said"] == ["remaining", "warnings"]


def test_a_handover_does_not_open_the_memory_to_a_worker_that_sees_only_its_task(team):
    from agents.gateway import shared

    class Caller:
        share = "task"

    payload = {"task": "build", "handover": {"done": "Half", "memory": [{"id": "M-1"}]}}
    kept, _ = shared(Caller, payload, [])
    assert kept["handover"] == {"done": "Half"}


def test_a_handover_tells_the_state_of_the_code(desk, monkeypatch):
    client, headers, ada, project = desk
    wid = open_workspace(client, headers, ada, project)
    edit = call(
        "code.replace",
        workspace=wid,
        revision=0,
        path="calc.py",
        old="a - b",
        new="a + b",
    )
    run_agent(client, headers, ada, monkeypatch, edit)
    ben, _ = connect(client, headers, "Ben", WORK)
    run = client.get("/runtime/runs", headers=headers).json()[0]
    client.post(
        f"/runtime/runs/{run['id']}/reassign",
        headers=headers,
        json={
            "agent": ben,
            "version": run["version"],
            "allow_provider": True,
            "note": "",
        },
    ).raise_for_status()
    code = client.get("/runtime/runs", headers=headers).json()
    packet = next(item for item in code if item["agent"] == ben)["checkpoint"][
        "handover"
    ]
    assert packet["code"]["revision"] == 1 and packet["code"]["changed"] == ["calc.py"]
    assert packet["code"]["tests"] == "never run"
    assert packet["not_said"] == ["done", "remaining", "warnings"]


# What a contribution is


def test_every_contribution_names_what_it_builds_on(desk, monkeypatch):
    client, headers, ada, project = desk
    first, second = (open_workspace(client, headers, ada, project) for _ in range(2))
    run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call(
            "code.replace",
            workspace=first,
            revision=0,
            path="calc.py",
            old="a - b",
            new="a + b",
        ),
        call("code.check", workspace=first),
        call("code.write", workspace=second, revision=0, path="new.py", text="A = 1\n"),
    )
    made = review(client, headers, first, "approve").raise_for_status().json()
    receipt = made["receipt"]
    assert (receipt["version"], receipt["parent"], receipt["revision"]) == (2, 1, 1)
    assert receipt["contributor"] == f"agent:{ada}" and receipt["task"] == "fix"
    before, after = receipt["files"]["calc.py"]
    assert before != after and len(after) == 64
    (approved,) = events(client, headers, "workspace.approve")
    text = json.dumps(receipt, sort_keys=True).encode()
    assert approved["payload"]["receipt"] == hashlib.sha256(text).hexdigest()

    review(client, headers, second, "rebase").raise_for_status()
    history = detail(client, headers, second)["history"]
    assert [(r["parent"], r["base"], r["merged"]) for r in history] == [
        (None, 1, None),
        (0, 1, None),
        (1, 2, 2),
    ]
    path = f"/projects/workspaces/{second}/revisions/"
    one = client.get(path + "1", headers=headers).raise_for_status().json()
    assert (one["contributor"], one["name"], one["task"]) == (
        f"agent:{ada}",
        "Ada",
        "fix",
    )
    assert list(one["files"]) == ["new.py"] and one["files"]["new.py"][0] is None
    assert list(client.get(path + "2", headers=headers).json()["files"]) == ["calc.py"]
    for wrong in ("9", "x", "-1", "99999999999"):
        assert client.get(path + wrong, headers=headers).status_code == 404


def test_a_merge_replaces_the_result_that_was_reviewed(desk, monkeypatch):
    """The old review and the old test were about other code."""
    client, headers, ada, project = desk
    ben = connect(client, headers, "Ben", [*WORK, "task.review"])[0]
    first = open_workspace(client, headers, ada, project)
    second = open_workspace(client, headers, ada, project)
    seen = run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call(
            "code.replace",
            workspace=first,
            revision=0,
            path="calc.py",
            old="a - b",
            new="a + b",
        ),
        call("code.check", workspace=first),
        call("code.write", workspace=second, revision=0, path="new.py", text="A = 1\n"),
    )
    assert seen
    rid = client.get("/runtime/runs", headers=headers).json()[0]["id"]
    with server.store.owner() as db:
        # A native agent names no workspace, a worker does.
        db.execute(
            """update agent_runs set checkpoint=jsonb_set(checkpoint,'{submission,workspace}',
            jsonb_build_object('id',%s::text,'revision',1)) where id=%s""",
            (second, rid),
        )
    client.post(
        "/runtime/reviews", headers=headers, json={"run": rid, "reviewer": ben}
    ).raise_for_status()
    assert client.get("/runtime/reviews", headers=headers).json()[0]["exact"]
    review(client, headers, first, "approve").raise_for_status()
    review(client, headers, second, "rebase").raise_for_status()
    run = client.get(f"/runtime/runs/{rid}", headers=headers).json()
    assert run["checkpoint"]["submission"]["workspace"]["revision"] == 2
    assert run["checkpoint"]["journal"][-1]["kind"] == "result_merged"
    assert not client.get("/runtime/reviews", headers=headers).json()[0]["exact"]


def test_a_result_is_not_accepted_while_its_code_moved_on(desk, monkeypatch):
    client, headers, ada, project = desk
    wid = open_workspace(client, headers, ada, project)
    run_agent(client, headers, ada, monkeypatch)
    rid = client.get("/runtime/runs", headers=headers).json()[0]["id"]
    with server.store.owner() as db:
        db.execute(
            """update agent_runs set checkpoint=jsonb_set(checkpoint,'{submission,workspace}',
            jsonb_build_object('id',%s::text,'revision',7)) where id=%s""",
            (wid, rid),
        )
    refused = control(client, headers, rid, "accept")
    assert refused.status_code == 409 and "revision 0" in refused.text


def test_code_needs_the_reviews_of_its_task(desk, monkeypatch):
    client, headers, ada, project = desk
    row = client.get("/plan/tasks", headers=headers).json()[0]
    task(client, headers, "fix", ada, reviews=1, revision=row["revision"])
    wid = open_workspace(client, headers, ada, project)
    edit = call(
        "code.replace",
        workspace=wid,
        revision=0,
        path="calc.py",
        old="a - b",
        new="a + b",
    )
    run_agent(
        client, headers, ada, monkeypatch, edit, call("code.check", workspace=wid)
    )
    assert detail(client, headers, wid)["reviews"] == {"needed": 1, "support": 0}
    refused = review(client, headers, wid, "approve")
    assert refused.status_code == 409 and "It has 0" in refused.text
    waive = {"without_reviews": True}
    assert review(client, headers, wid, "approve", "", **waive).status_code == 422
    review(client, headers, wid, "approve", "I read it", **waive).raise_for_status()
    (waived,) = events(client, headers, "agent.review.waived")
    assert waived["payload"]["reason"] == "I read it"


# What a result must be


@pytest.mark.parametrize(
    ("kind", "content", "good"),
    [
        ("json", b'{"a": 1}', True),
        ("json", b"{a: 1}", False),
        ("json", b"[" * 100_000, False),
        ("csv", b"a,b\n1,2\n", True),
        ("csv", b"a,b\n1,2,3\n", False),
        ("csv", b"only one column\n", False),
        ("text", b"  \n", False),
        ("text", b"\xff\xfe", False),
        ("markdown", b"# Title", True),
    ],
)
def test_a_format_is_read_and_not_believed(kind, content, good):
    assert contracts.readable(kind, content) is good


def test_a_file_must_have_the_format_that_was_asked(team):
    rid = submitted(team, b"not json", format="json")
    refused = control(team.client, team.headers, rid, "accept")
    assert refused.status_code == 409 and "format json" in refused.text
    control(
        team.client, team.headers, rid, "revise", message="Send JSON"
    ).raise_for_status()
    job = team.claude_worker.claim()
    team.claude_worker.upload(job, "data.json", b"[1]").raise_for_status()
    team.claude_worker.finish(job).raise_for_status()
    team.accept(rid)


def test_somebody_must_judge_each_condition(team):
    rid = submitted(team, conditions=["It is complete"], failures=["It names a person"])
    refused = control(team.client, team.headers, rid, "accept")
    assert refused.status_code == 409
    assert (
        "It is complete" in refused.text
        and "Must not happen: It names a person" in refused.text
    )
    shown = team.run(rid)["contract"]
    assert [(item["by"], item["met"]) for item in shown] == [("judgement", False)] * 2
    control(team.client, team.headers, rid, "accept", confirmed=True).raise_for_status()
    (noted,) = events(team.client, team.headers, "agent.contract.confirmed")
    assert len(noted["payload"]["confirmed"]) == 2


def test_a_reviewer_can_judge_the_conditions(team):
    rid = submitted(team, conditions=["It is complete"])
    seen = judge(team, rid, checked(criteria="met", C1="met"), limitations="No tests")
    assert (
        seen["explicit"]
        and seen["limitations"] == "No tests"
        and seen["confidence"] == "medium"
    )
    team.accept(rid)


def test_a_person_cannot_wave_through_what_a_reviewer_found_wrong(team):
    rid = submitted(team, conditions=["It is complete"])
    seen = judge(team, rid, checked(criteria="met", C1="not_met"))
    assert seen["verdict"] == "supports" and not seen["explicit"]
    sure = {"confirmed": True}
    assert control(team.client, team.headers, rid, "accept", **sure).status_code == 409
    gaps = {"without_contract": True, "message": "Good enough", **sure}
    # A verdict that contradicts itself is open like a dispute.
    refused = control(team.client, team.headers, rid, "accept", **gaps)
    assert refused.status_code == 409 and "disputed review" in refused.text
    team.client.post(
        f"/runtime/reviews/{seen['id']}/resolve",
        headers=team.headers,
        json={"resolution": "overruled", "note": "It is complete"},
    ).raise_for_status()
    control(team.client, team.headers, rid, "accept", **sure).raise_for_status()


# Independent reviews


def test_a_reviewer_gets_the_requirements_and_not_only_the_claim(team):
    rid = submitted(team, output="A table", failures=["It is empty"])
    ask(team, rid)
    job = team.codex_worker.claim()
    given = job["context"]["review"]
    assert given["original"]["instructions"] and given["files"]
    assert [item["id"] for item in given["requirements"]] == [
        "criteria",
        "output",
        "F1",
    ]
    from bridges.runtimes import prompt, report_schema

    fields = report_schema(job)["properties"]["verdict"]["anyOf"][0]["properties"]
    assert "checks" in fields and "proves nothing" in prompt(job, False)


@pytest.mark.parametrize(
    ("checks", "counts"),
    [
        ({"criteria": "met"}, True),
        ({"criteria": "met?"}, False),
        ({"criteria": "not_checked"}, False),
        ({"other": "met"}, False),
        ({}, False),
    ],
)
def test_support_without_an_own_check_does_not_count(team, checks, counts):
    automatic(team)
    task(team.client, team.headers, "build", team.claude, reviews=1)
    rid = start(team.client, team.headers, "build", allow_provider=True)
    with server.store.owner() as db:
        db.execute("update agents set paused=true where id=%s", (team.native,))
    team.claude_worker.finish(team.claude_worker.claim()).raise_for_status()
    job = team.codex_worker.claim()
    verdict = checked(**{k: "met" if v == "met?" else v for k, v in checks.items()})
    if checks.get("criteria") == "met?":
        verdict["checks"][0]["how"] = " "
    team.codex_worker.finish(job, verdict=verdict).raise_for_status()
    answer = control(team.client, team.headers, rid, "accept")
    assert answer.status_code == (200 if counts else 409)


def test_nobody_reviews_a_task_that_it_worked_on(team):
    task(team.client, team.headers, "build", team.codex)
    team.assign("build", agents=[team.claude, team.codex]).raise_for_status()
    team.codex_worker.finish(
        team.codex_worker.claim(),
        "handoff",
        handoff={"to": team.claude, "note": "Yours"},
    ).raise_for_status()
    team.claude_worker.finish(team.claude_worker.claim()).raise_for_status()
    refused = team.client.post(
        "/runtime/reviews",
        headers=team.headers,
        json={"run": team.latest("build")["id"], "reviewer": team.codex},
    )
    assert refused.status_code == 422 and "worked on the task" in refused.text


def test_reviewers_with_the_same_model_do_not_count_when_another_is_asked():

    base = {
        "exact": True,
        "verdict": "supports",
        "explicit": True,
        "resolution": None,
    }
    found = [
        {**base, "reviewer": 1, "other_model": False},
        {**base, "reviewer": 2, "other_model": True},
    ]
    assert supporters(found) == {1, 2}
    assert supporters(found, other_model=True) == {2}


# Finished is not accepted


def test_a_worker_that_says_completed_is_not_accepted(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as first,
        client.websocket_connect("/stream") as second,
    ):
        headers = owner(first, room)
        mission(client, headers)
        key = client.post(
            "/keys",
            json={"name": "Hand"},
            headers={**headers, "X-Owner": room["owner"]},
        ).json()["api_key"]
        worker = key_join(second, room, "Hand", key, False)[0]
        aid = agent(client, headers, "Hands", provider="external")
        client.put(
            f"/agents/{aid}/worker",
            headers={**headers, "X-Worker-Key": key},
            json={"name": "Hand"},
        ).raise_for_status()
        task(client, headers, "one")
        job = client.post("/plan/claim", headers=worker).raise_for_status().json()
        client.post(
            "/plan/tasks/one/result",
            headers=worker,
            json={"lease": job["lease"], "outcome": "completed", "result": "Done"},
        ).raise_for_status()
        row = client.get("/plan/tasks", headers=headers).json()[0]
        assert row["status"] == "completed" and row["accepted"] is None
        finish = {"revision": 1}
        refused = client.post("/operations/accept", headers=headers, json=finish)
        assert refused.status_code == 409 and "results of: one" in refused.text
        path, body = "/plan/tasks/one/accept", {"revision": row["revision"]}
        assert client.post(path, headers=worker, json=body).status_code == 403
        client.post(path, headers=headers, json=body).raise_for_status()
        assert client.post(path, headers=headers, json=body).status_code == 409
        client.post(
            "/operations/accept", headers=headers, json=finish
        ).raise_for_status()
        (noted,) = events(client, headers, "task.accepted")
        assert noted["actor"] == "Owner"


def test_an_accepted_run_names_who_accepted_and_a_new_revision_starts_again(
    desk, monkeypatch
):
    client, headers, _, _ = desk
    script(monkeypatch, {"Ada": [submit()]})
    rid = start(client, headers, "fix")
    wait_state(client, headers, rid, "verifying")
    control(client, headers, rid, "accept").raise_for_status()
    assert client.get("/plan/tasks", headers=headers).json()[0]["accepted"] == "Owner"
    client.put(
        "/plan/mission",
        headers=headers,
        json={"revision": 1, "objective": "Again", "affected": ["fix"]},
    ).raise_for_status()
    row = client.get("/plan/tasks", headers=headers).json()[0]
    assert (row["status"], row["accepted"]) == ("waiting", None)


def test_earlier_records_stay_valid_after_the_upgrade(team):
    """Reviews from before had no checks. Finished tasks had nobody who accepted them."""
    rid = submitted(team)
    judge(team, rid, {"verdict": "supports", "confidence": "high"})
    team.accept(rid)
    with server.store.owner() as db:
        back_to(db, 36)
    server.store.setup(server.store.owner_url)
    seen = team.get(f"/runtime/reviews?run={rid}")[0]
    assert seen["checks"] is None and seen["explicit"]
    row = next(r for r in team.get("/plan/tasks") if r["key"] == "build")
    assert row["accepted"] == "system"
