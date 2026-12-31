"""Handing work over, editing the same files, required reviews and splitting work."""

# ruff: noqa: F811

import io
import time
import zipfile

import pytest
from office_team import control, start, task
from test_mixed_team import team  # noqa: F401
from test_workspaces import (  # noqa: F401
    archive,
    call,
    desk,
    detail,
    open_workspace,
    review,
    run_agent,
)

import server
from missions import workspaces

VERDICT = {
    "verdict": "supports",
    "confidence": "high",
    "checks": [{"id": "criteria", "result": "met", "how": "Opened the file"}],
}


def automatic(team):
    team.client.put(
        "/plan/mission",
        headers=team.headers,
        json={"revision": 1, "objective": "Prepare the notes", "mode": "automatic"},
    ).raise_for_status()


def test_a_handover_carries_the_state_of_the_work_and_its_files(team):
    task(team.client, team.headers, "build", team.claude)
    team.assign("build", agents=[team.claude, team.codex]).raise_for_status()
    job = team.claude_worker.claim()
    assert job["context"]["handover"] == {}
    team.claude_worker.upload(job, "half.txt", b"half").raise_for_status()
    team.claude_worker.finish(
        job,
        "handoff",
        handoff={
            "to": team.codex,
            "note": "Codex knows this library",
            "done": "Read the format",
            "remaining": "Write the parser",
            "warnings": "Not tested",
        },
    ).raise_for_status()
    got = team.codex_worker.claim()
    given = got["context"]["handover"]
    assert given["from"] == "Claude" and given["reason"] == "Codex knows this library"
    assert (given["done"], given["remaining"]) == (
        "Read the format",
        "Write the parser",
    )
    assert [item["name"] for item in given["files"]] == ["half.txt"]
    assert given["folder"] in got["inputs"]
    data = team.codex_worker.on(got, "inputs", "GET").raise_for_status().content
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        assert packed.read(given["folder"] + "/files/half.txt") == b"half"
    # A person moves it on. The second handover keeps one step of the first.
    team.client.post(
        f"/runtime/runs/{got['run']}/reassign",
        headers=team.headers,
        json={
            "agent": team.native,
            "version": team.run(got["run"])["version"],
            "allow_provider": True,
            "note": "Needs a test",
        },
    ).raise_for_status()
    last = team.latest("build")["checkpoint"]["handover"]
    assert last["from"] == "Codex" and last["reason"].endswith("Needs a test")
    assert last["before"]["remaining"] == "Write the parser"
    assert "before" not in last["before"]


def test_separate_changes_in_one_file_merge(desk, monkeypatch):
    client, headers, ada, _ = desk
    lines = "".join(f"line {n}\n" for n in range(20))
    project = client.post(
        "/projects?name=doc", headers=headers, content=archive({"doc.txt": lines})
    ).json()["id"]
    first, second = (open_workspace(client, headers, ada, project) for _ in range(2))
    seen = run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call(
            "code.replace",
            workspace=first,
            revision=0,
            path="doc.txt",
            old="line 1\n",
            new="LINE 1\n",
        ),
        call(
            "code.replace",
            workspace=second,
            revision=0,
            path="doc.txt",
            old="line 18\n",
            new="LINE 18\n",
        ),
        call("code.check", workspace=first),
    )
    # The second writer is told at once that somebody else changes this file.
    assert "Also changed by Ada (fix)" in str(seen[2]["recent_checkpoints"])
    assert detail(client, headers, second)["others"][0]["paths"] == ["doc.txt"]
    monkeypatch.setattr(workspaces, "verified", lambda *_: "check")
    review(client, headers, first, "approve").raise_for_status()
    done = review(client, headers, second, "rebase").raise_for_status().json()
    assert done["merged"] == ["doc.txt"] and not done["conflicts"]
    review(client, headers, second, "approve", merge_read=True).raise_for_status()
    data = client.get(f"/projects/{project}/export?version=3", headers=headers).content
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        text = packed.read("doc.txt").decode()
    assert "LINE 1\n" in text and "LINE 18\n" in text


def test_a_merge_needs_a_new_check(desk, monkeypatch):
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
        call(
            "code.write", workspace=second, revision=0, path="README.md", text="New\n"
        ),
    )
    review(client, headers, first, "approve").raise_for_status()
    before = detail(client, headers, second)
    done = review(client, headers, second, "rebase").raise_for_status().json()
    # The tests of the merged code start on their own.
    assert done["check"]
    for _ in range(200):
        merged = detail(client, headers, second)
        if merged["verified_by"]:
            break
        time.sleep(0.05)
    assert merged["digest"] != before["digest"] and merged["merge"] == 2
    assert merged["checks"][0]["revision"] == merged["head"]
    # A passed test is not a look at the result.
    refused = review(client, headers, second, "approve")
    assert refused.status_code == 409 and "Read the merged result" in refused.text
    review(client, headers, second, "approve", merge_read=True).raise_for_status()


def test_an_agent_resolves_marked_conflicts(desk, monkeypatch):
    client, headers, ada, project = desk
    first, second = (open_workspace(client, headers, ada, project) for _ in range(2))
    edit = {"revision": 0, "path": "calc.py", "old": "a - b"}
    run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call("code.replace", workspace=first, new="a + b", **edit),
        call("code.check", workspace=first),
        call("code.replace", workspace=second, new="b + a", **edit),
    )
    review(client, headers, first, "approve").raise_for_status()
    refused = review(client, headers, second, "rebase")
    assert refused.status_code == 409 and "same lines: calc.py" in refused.text
    review(client, headers, second, "merge", "Keep one").raise_for_status()
    item = detail(client, headers, second)
    assert item["unresolved"] == ["calc.py"] and not item["stale"]
    assert item["note"].startswith("Resolve the marked conflicts in: calc.py. Keep one")
    monkeypatch.setattr(workspaces, "verified", lambda *_: "check")
    refused = review(client, headers, second, "approve")
    assert refused.status_code == 409 and "Conflicts remain" in refused.text


def test_deleted_and_binary_files_are_never_merged(desk):
    text, clash = workspaces.merge_text(b"a\x00b", b"a\x00c", b"a\x00d")
    assert text is None and clash
    text, clash = workspaces.merge_text(b"1\n2\n3\n", b"1\n2\n4\n", b"0\n2\n3\n")
    assert (text, clash) == (b"0\n2\n4\n", False)
    text, clash = workspaces.merge_text(b"1\n", b"2\n", b"3\n")
    assert clash and workspaces.OURS.encode() in text


@pytest.mark.parametrize("ending", ["supported", "waived"])
def test_required_reviews_come_before_acceptance(team, ending):
    automatic(team)
    task(team.client, team.headers, "build", team.claude, reviews=1)
    rid = start(team.client, team.headers, "build", allow_provider=True)
    with server.store.connect() as db:
        db.execute("update agents set paused=true where id=%s", (team.native,))
    job = team.claude_worker.claim()
    team.claude_worker.upload(job, "a.txt", b"one").raise_for_status()
    team.claude_worker.finish(job).raise_for_status()
    refused = control(team.client, team.headers, rid, "accept")
    assert refused.status_code == 409 and "It has 0" in refused.text
    if ending == "waived":
        waive = {"without_reviews": True}
        bare = control(team.client, team.headers, rid, "accept", **waive)
        assert bare.status_code == 422
        control(
            team.client, team.headers, rid, "accept", message="I read it", **waive
        ).raise_for_status()
        events = team.get("/plan/events")
        waived = [e for e in events if e["kind"] == "agent.review.waived"]
        assert waived[0]["payload"]["reason"] == "I read it"
        return
    # The other tool was asked without a request by anyone.
    check = team.codex_worker.claim()
    assert check["context"]["review"]["author"] == "Claude"
    team.codex_worker.finish(check, verdict=VERDICT).raise_for_status()
    # The same words with another file are another result, and need another review.
    control(
        team.client, team.headers, rid, "revise", message="Fix a.txt"
    ).raise_for_status()
    job = team.claude_worker.claim()
    team.claude_worker.upload(job, "a.txt", b"two").raise_for_status()
    team.claude_worker.finish(job).raise_for_status()
    assert control(team.client, team.headers, rid, "accept").status_code == 409
    check = team.codex_worker.claim()
    team.codex_worker.finish(check, verdict=VERDICT).raise_for_status()
    team.accept(rid)


def test_missing_reviewers_are_reported(team):
    task(team.client, team.headers, "build", team.claude, reviews=2)
    team.assign("build", agents=[team.claude]).raise_for_status()
    team.claude_worker.finish(team.claude_worker.claim()).raise_for_status()
    missing = [
        e for e in team.get("/plan/events") if e["kind"] == "agent.review.missing"
    ]
    assert missing[0]["payload"] == {
        "run": missing[0]["payload"]["run"],
        "needed": 2,
        "asked": 0,
    }


def test_subtasks_without_a_name_are_spread_over_the_team(team):
    automatic(team)
    task(team.client, team.headers, "build", team.claude)
    start(team.client, team.headers, "build", allow_provider=True)
    job = team.claude_worker.claim()
    parts = [
        {
            "key": key,
            "title": f"Part {key}",
            "instructions": f"Do {key}",
            "criteria": "Done",
            "assignee": None,
        }
        for key in ("one", "two")
    ]
    team.claude_worker.finish(
        job, "delegate", delegation={"tasks": parts}
    ).raise_for_status()
    (split,) = team.get("/runtime/delegations")
    chosen = {item["assignee"] for item in split["tasks"]}
    assert chosen == {team.codex, team.native}


def test_nobody_for_a_subtask_is_a_refusal(team):
    automatic(team)
    task(team.client, team.headers, "build", team.claude)
    rid = start(team.client, team.headers, "build", allow_provider=True)
    part = {
        "key": "one",
        "title": "Part",
        "instructions": "Do it",
        "criteria": "Done",
        "capabilities": ["welding"],
    }
    team.claude_worker.finish(
        team.claude_worker.claim(), "delegate", delegation={"tasks": [part]}
    ).raise_for_status()
    note = team.run(rid)["checkpoint"]["journal"][-1]
    assert note["kind"] == "delegate_rejected" and "No agent can take" in note["reason"]


def test_teammates_show_what_they_work_on(team):
    for key, aid in (("build", team.claude), ("docs", team.codex)):
        task(team.client, team.headers, key, aid)
        start(team.client, team.headers, key, allow_provider=True)
    team.codex_worker.claim()
    mates = team.claude_worker.claim()["context"]["teammates"]
    busy = {mate["name"]: mate.get("working_on") for mate in mates}
    assert busy["Codex"] == ["docs"] and busy["Tester"] is None


def test_the_external_prompt_explains_a_handover():
    from bridges.runtimes import SHARED, TAKEN, prompt

    job = {
        "permissions": [],
        "policy": {"access": "write"},
        "instructions": [],
        "context": {"handover": {"from": "Ada"}, "shared_edits": [{"paths": ["a"]}]},
    }
    assert TAKEN in prompt(job, False) and SHARED in prompt(job, False)
    job["context"] = {"handover": {}, "shared_edits": []}
    assert TAKEN not in prompt(job, False)
