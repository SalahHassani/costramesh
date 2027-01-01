"""Faults that the security check of 2027-01-01 found. Each test failed before its fix."""

import difflib
import json
import time

import httpx
import psycopg
import pytest
from office_team import agent, owner
from starlette.websockets import WebSocketDisconnect
from test_membership import create, key_join
from test_receipts import accepted, publish
from test_workspaces import call, desk, detail, open_workspace, run_agent  # noqa: F401

import recovery
import server
from agents import agent_actions, tool_runtime
from bridges import remote, runtimes
from core import text_diff
from core.local_db import local
from missions import workspaces

JOB = {"permissions": [], "policy": {"access": "write"}, "context": {}}


def quick(run, seconds=2):
    begun = time.monotonic()
    result = run()
    assert time.monotonic() - begun < seconds
    return result


def test_a_remote_answer_cannot_hold_up_the_worker():
    text = "```{" * 50_000
    assert quick(lambda: runtimes.parse_report(text, JOB))["summary"] == text
    deep = "[" * 200_000
    assert quick(lambda: runtimes.parse_report(deep, JOB))["outcome"] == "submit"


def test_a_report_may_hold_a_fence_of_its_own():
    report = {"outcome": "submit", "summary": "Use ```x``` here"}
    text = f"Sure.\n```json\n{json.dumps(report)}\n```\nDone."
    assert runtimes.parse_report(text, JOB)["summary"] == report["summary"]


def test_a_model_answer_of_spaces_cannot_hold_up_the_worker():
    text = "```\n" + " " * 200_000 + "x"
    assert quick(lambda: agent_actions.document(text)) == text
    assert agent_actions.document(' ```json \n{"a": 1}\n ``` ') == '{"a": 1}'


@pytest.mark.parametrize("page", ["<script " * 60_000, "<" * 500_000])
def test_a_web_page_cannot_hold_up_the_server(monkeypatch, page):
    monkeypatch.setenv("MESH_WEB_HOSTS", "docs.example.org")
    answer = httpx.MockTransport(lambda _: httpx.Response(200, html=page))
    real = httpx.Client
    monkeypatch.setattr(
        tool_runtime.httpx,
        "Client",
        lambda **kw: real(transport=answer, follow_redirects=False),
    )
    url = {"url": "https://docs.example.org/"}
    quick(lambda: tool_runtime.fetch_page(None, None, None, url))


def test_deep_json_of_a_remote_agent_is_an_unusable_answer(monkeypatch):
    link = object.__new__(remote.A2A)
    link.url, link.most, link.requests = "https://a.example.org", 9, 0
    link.protocol = next(iter(remote.A2A.NAMES))
    monkeypatch.setattr(link, "fetch", lambda *_, **__: (200, "[" * 200_000))
    with pytest.raises(remote.Failure, match="no usable answer"):
        link.call(0, {})
    link.card()


def test_comparing_two_texts_has_a_limit():
    old = "\n".join(str(i % 100) for i in range(40_000))
    new = "\n".join(str(-i % 100) for i in range(40_000))
    diff = quick(lambda: text_diff.unified(old, new, "a", "b"))
    assert diff.count("\n-") >= 30_000


@pytest.mark.parametrize(
    "old,new",
    [
        ("a\nb\nc\n", "a\nx\nc\n"),
        ("", "a\nb\n"),
        ("a\n", ""),
        (
            "\n".join(map(str, range(40))) + "\n",
            "\n".join(map(str, range(1, 41))) + "\n",
        ),
    ],
)
def test_an_ordinary_diff_is_what_it_was(old, new):
    usual = difflib.unified_diff(
        old.splitlines(), new.splitlines(), "a", "b", lineterm=""
    )
    assert text_diff.unified(old, new, "a", "b") == "\n".join(usual)


def test_a_reviewer_sees_every_change_or_is_told(desk, monkeypatch):  # noqa: F811
    client, headers, ada, project = desk
    wid = open_workspace(client, headers, ada, project)
    hidden = "# note\u2028import os\n"
    run_agent(
        client,
        headers,
        ada,
        monkeypatch,
        call("code.write", workspace=wid, revision=0, path="a.py", text=hidden),
        call("code.write", workspace=wid, revision=1, path="b.py", text="x\n" * 2000),
    )
    first, second = detail(client, headers, wid)["changes"]
    assert "+# note\u2028import os" in first["diff"] and not first["truncated"]
    assert second["truncated"] is False
    monkeypatch.setattr(workspaces, "SHOWN", 1000)
    _, second = detail(client, headers, wid)["changes"]
    assert second["truncated"] and len(second["diff"]) == 1000


def test_a_character_that_only_looks_like_a_line_end_is_a_change():
    diff = text_diff.unified("# a\u2028run()\n", "# a\nrun()\n", "a", "b")
    assert "-# a\u2028run()" in diff and "+run()" in diff
    assert "No newline" in text_diff.unified("a\n", "a", "a", "b")


def test_the_digest_of_a_restricted_file_needs_a_grant(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as page,
        client.websocket_connect("/stream") as other,
    ):
        boss = owner(page, room)
        file = client.post(
            "/files",
            headers={**boss, "X-Filename": "pay.txt", "X-Restricted": "true"},
            content=b"4000",
        ).json()["id"]
        key = client.post(
            "/keys",
            json={"name": "Eve", "role": "worker", "human": True},
            headers={**boss, "X-Owner": room["owner"]},
        ).json()["api_key"]
        eve = key_join(other, room, "Eve", key, True)[0]
        mine, hers = (
            client.get(f"/audit/files/{file}", headers=who).json()[0]
            for who in (boss, eve)
        )
        assert mine["sha256"] and hers["name"] == "pay.txt" and hers["sha256"] is None
        made = client.post(
            "/shared-memory",
            headers=eve,
            json={
                "category": "fact",
                "title": "Pay",
                "content": "See the file",
                "evidence": [{"kind": "file", "id": file}],
            },
        ).raise_for_status()
        shown = client.get(f"/shared-memory/{made.json()['id']}", headers=eve)
        assert file in shown.text and "sha256" not in shown.text


def test_the_audit_pages_do_not_name_the_private_agents_of_others(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as page,
        client.websocket_connect("/stream") as other,
    ):
        boss = owner(page, room)
        agent(client, boss, "Secret-plan", shared=False)
        key = client.post(
            "/keys",
            json={"name": "Eve", "role": "worker", "human": True},
            headers={**boss, "X-Owner": room["owner"]},
        ).json()["api_key"]
        eve = key_join(other, room, "Eve", key, True)[0]
        for path in ("/audit/events", "/audit/report"):
            assert "Secret-plan" in str(client.get(path, headers=boss).json()["agents"])
            assert client.get(path, headers=eve).json()["agents"] == {}


def test_a_withdrawn_receipt_stays_withdrawn_after_a_restore(
    client, monkeypatch, tmp_path
):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        publish(client, headers)
        recovery.backup(server.store.url, tmp_path / "backup")
    for keep, live in ((False, 0), (True, 1)):
        with local(tmp_path / f"new{keep}", fresh=True) as url:
            recovery.restore_server(tmp_path / "backup", url, keep_members=keep)
            with psycopg.connect(url) as db:
                found = db.execute(
                    "select count(*) from mission_receipts where revoked is null"
                ).fetchone()
            assert found == (live,)


def test_refused_joins_count_against_the_address(client, monkeypatch):
    monkeypatch.setenv("MESH_REFUSED_PER_MINUTE", "3")
    codes = []
    wrong = {"sandbox_id": "none", "name": "Eve", "human": True, "api_key": "x"}
    for _ in range(6):
        try:
            with client.websocket_connect("/stream") as page:
                page.send_json(wrong)
                codes.append(page.receive()["code"])
        except WebSocketDisconnect as closed:
            codes.append(closed.code)
    assert codes[:3] == [1008] * 3 and codes[-1] == 1013
