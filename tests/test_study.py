"""M104: the study compares three ways of working, and its judge does not know which."""

import contextlib
import json
import os
import subprocess
import sys

import pytest

from examples import study


def fake(config, task, repeat=1, **values):
    return {
        "task": task,
        "config": config,
        "repeat": repeat,
        "answer": f"Claude 1 says this about {task}, as the Author and Codex 2 agreed.",
        "failure": "",
        "seconds": 10.0,
        "tokens": 100,
        "reported_usd": None,
        "estimated_usd": 0.01,
        "unknown_cost_attempts": 0,
        "runs": 1,
        **values,
    }


def test_the_task_set():
    tasks = study.load_tasks()
    assert len(tasks) == 20
    assert len({task["id"] for task in tasks}) == 20
    for task in tasks:
        assert task["instructions"] and len(task["checks"]) >= 2
        # What the judge looks for is never sent to an agent.
        assert not any(check in task["instructions"] for check in task["checks"])


def test_the_judge_cannot_see_the_configuration():
    tasks = [task["id"] for task in study.load_tasks()[:4]]
    records = [fake(config, task) for task in tasks for config in study.CONFIGS]
    text, form, key = study.blind(records, seed=7)
    for word in ("single", "reviewed", "team", "Claude", "Codex", "Author", "seconds"):
        assert word not in text and word not in form, word
    assert len(key) == 12
    ordered = [(key[item]["task"], key[item]["config"]) for item in key]
    assert ordered != [(r["task"], r["config"]) for r in records]
    assert set(ordered) == {(r["task"], r["config"]) for r in records}


def judged(key, accept):
    return {
        item: {"accepted": accept(place), "corrections": 0 if accept(place) else 2}
        for item, place in key.items()
    }


def test_the_report_says_when_a_team_does_not_do_better():
    tasks = [task["id"] for task in study.load_tasks()[:3]]
    records = [fake(config, task) for task in tasks for config in study.CONFIGS]
    records[-1].update(tokens=900, estimated_usd=None, unknown_cost_attempts=1)
    _, _, key = study.blind(records, seed=1)
    good = judged(
        key, lambda place: not (place["config"] == "team" and place["task"] == tasks[0])
    )
    result = study.score(records, key, good)
    single, team = result["configs"]["single"], result["configs"]["team"]
    assert (single["accepted"], single["judged"]) == (3, 3)
    assert (team["accepted"], team["corrections"]) == (2, 2)
    assert team["tokens"] == 1100 and team["unknown_cost_attempts"] == 1
    assert result["against_single"]["team"] == {"better": 0, "same": 2, "worse": 1}
    assert "team did not do better than one agent" in study.summary(result)
    missing = dict(list(good.items())[1:])
    with pytest.raises(ValueError, match="not judged"):
        study.score(records, key, missing)


def test_the_three_ways_run_with_scripted_agents(tmp_path):
    raw = tmp_path / "raw.json"
    command = [sys.executable, "-m", "examples.study"]
    done = subprocess.run(
        [*command, "run", "--scripted", "--tasks", "2", "--repeats", "1"]
        + ["--output", str(raw)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    result = json.loads(raw.read_text())
    assert result["scripted"] is True
    records = result["records"]
    assert len(records) == 6 and not any(r["failure"] for r in records), records
    assert all(r["answer"] and r["tokens"] for r in records)
    runs = {r["config"]: r["runs"] for r in records}
    assert runs == {"single": 1, "reviewed": 2, "team": 3}
    subprocess.run([*command, "sheet", str(raw)], check=True, capture_output=True)
    sheet = tmp_path / "raw-sheet"
    form = (sheet / "judgments.csv").read_text().splitlines()
    filled = [form[0]] + [line.split(",")[0] + ",yes,0," for line in form[1:]]
    (sheet / "judgments.csv").write_text("\n".join(filled) + "\n")
    scored = subprocess.run(
        [*command, "score", str(raw)], check=True, capture_output=True, text=True
    )
    assert "SCRIPTED" in scored.stdout


def test_a_dispute_leads_to_one_revision(tmp_path):
    raw = tmp_path / "raw.json"
    command = [sys.executable, "-m", "examples.study", "run", "--scripted"]
    done = subprocess.run(
        [*command, "--tasks", "1", "--repeats", "1", "--output", str(raw)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
        env={**os.environ, "SCRIPTED_DISPUTE": "1"},
    )
    assert done.returncode == 0, done.stderr[-2000:]
    records = {r["config"]: r for r in json.loads(raw.read_text())["records"]}
    reviewed = records["reviewed"]
    assert reviewed["revised"] and not reviewed["failure"] and reviewed["answer"]
    assert not records["single"]["revised"] and not records["team"]["revised"]


def test_a_stopped_study_compares_only_whole_tasks():
    """A plan that runs out in the middle leaves tasks that one way never tried."""
    tasks = [task["id"] for task in study.load_tasks()[:2]]
    records = [fake(config, task) for task in tasks for config in study.CONFIGS][:-1]
    _, _, key = study.blind(records, seed=1)
    result = study.score(records, key, judged(key, lambda place: True))
    assert result["against_single"]["team"] == {"better": 0, "same": 1, "worse": 0}
    assert result["left_out"] == [f"{tasks[1]} 1"]
    # Totals of ways that did a different number of tasks cannot be compared.
    assert {found["judged"] for found in result["configs"].values()} == {1}
    assert "them: 1 task" in study.summary(result)


def test_a_failed_attempt_keeps_what_it_used(monkeypatch, tmp_path):
    class Stub:
        def call(self, method, path):
            assert (method, path) == ("GET", "/runtime/runs")
            return [{"id": "r1"}]

        def report(self, run):
            cost = {"reported_usd": 0.5, "estimated_usd": None}
            return {
                "tokens": {"input_tokens": 70, "output_tokens": 7},
                "cost": {**cost, "attempts_of_unknown_cost": 0},
            }

    @contextlib.contextmanager
    def sandbox(*_):
        yield Stub(), ["one"]

    def way(*_):
        raise TimeoutError("The review gave no verdict.")

    monkeypatch.setattr(study, "sandbox", sandbox)
    monkeypatch.setitem(study.WAYS, "single", (way, 1))
    task = study.load_tasks()[0]
    found = study.attempt(tmp_path, "a", "single", task, 1, True, 1, 1)
    assert "no verdict" in found["failure"]
    assert (found["tokens"], found["reported_usd"], found["runs"]) == (77, 0.5, 1)


def test_paid_results_are_never_replaced(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text("paid")
    done = subprocess.run(
        [sys.executable, "-m", "examples.study", "run", "--scripted"]
        + ["--output", str(raw)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode != 0 and "exists" in done.stderr
    assert raw.read_text() == "paid"
