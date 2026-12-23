"""The validation must notice wrong answers. A validation that always passes proves nothing."""

import json

import pytest
from gateway_worker import Worker
from office_team import mission, owner
from test_external_worker import Desk
from test_gateway import run_of
from test_membership import create

from examples import validation


def test_only_the_calculated_answer_counts():
    text, totals = validation.table(1)
    assert sum(totals.values()) == sum(int(row.split(",")[1]) for row in text.split())
    line = "ANSWER " + json.dumps(totals)
    assert validation.answer("Done.\n" + line) == totals
    assert validation.answer("Done.\n**" + line + "**") == totals
    # The last line counts, and a claim without an answer is no answer.
    assert validation.answer(f"{line}\nANSWER {{}}") == {}
    for text in ("", None, "All correct!", "ANSWER", "ANSWER {broken}"):
        assert validation.answer(text) is None


def test_unknown_results_stay_unknown(capsys):
    bench = object.__new__(validation.Bench)
    bench.rows = []
    run = {"state": "verifying", "step_count": 1, "checkpoint": {}, "steps": []}
    bench.note("code", "Codex", run, None, "No test image")
    bench.note("answer", "Codex", run, False)
    first, second = bench.complete()
    assert (first["correct"], first["report"]) == (None, None)
    assert second["problem"] == "The answer is wrong."
    assert "not checked" in capsys.readouterr().out


@pytest.mark.parametrize("wrong", [False, True])
def test_a_wrong_answer_is_reported(client, tmp_path, monkeypatch, wrong):
    """One case against the server, with an agent that miscounts."""
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)

        def call(method, path, **values):
            extra = {**headers, **values.pop("headers", {})}
            reply = client.request(method, path, headers=extra, **values)
            return reply.raise_for_status().json()

        aid, token = validation.external(call, "Fixture")
        desk = Desk(client, headers, aid, token, tmp_path)
        bench = object.__new__(validation.Bench)
        bench.call, bench.rows, bench.agents = call, [], {"Fixture": aid}

        def finish(rid):
            worker = Worker(client, token)
            worker.register().raise_for_status()
            job = worker.claim()
            _, totals = validation.table(0)
            if wrong:
                totals[min(totals)] += 1
            text = "Checked twice!\nANSWER " + json.dumps(totals)
            worker.finish(job, summary=text).raise_for_status()
            return run_of(client, headers, rid)

        monkeypatch.setattr(bench, "finish", finish)
        validation.case_answer(bench)
        row = bench.complete()[0]
        assert row["correct"] is not wrong
        assert row["report"]["outcome"] == ("rejected" if wrong else "accepted")
        (line,) = validation.summary(bench.rows)
        assert (line["right"], line["checked"]) == (int(not wrong), 1)
        assert line["accepted_share"] == (0 if wrong else 1)
        state = "cancelled" if wrong else "completed"
        assert desk.run(call("GET", "/runtime/runs")[0]["id"])["state"] == state
