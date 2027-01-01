"""Paid benchmarks stay opt-in, and expected results stay out of model input."""

import pytest

import benchmark


def test_hosted_benchmarks_need_authorization_key_and_budget(monkeypatch):
    monkeypatch.delenv("MESH_LIVE_ALLOW_PAID", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    with pytest.raises(SystemExit):
        benchmark.authorize("openai", 1000)
    monkeypatch.setenv("MESH_LIVE_ALLOW_PAID", "1")
    with pytest.raises(SystemExit):
        benchmark.authorize("openai", 0)
    assert benchmark.authorize("openai", 1000) == "synthetic"
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(SystemExit):
        benchmark.authorize("openai", 1000)


@pytest.mark.parametrize("name", sorted(benchmark.MISSIONS))
def test_missions_are_consistent(name):
    mission = benchmark.MISSIONS[name]
    keys = [work.key for work in mission.tasks]
    assert len(set(keys)) == len(keys)
    assert all(set(work.after) <= set(keys) for work in mission.tasks)
    assert mission.expected


def test_a_provider_that_counts_no_tokens_is_reported_as_unknown():
    receipt = {"input_tokens": None, "output_tokens": 5, "cached_tokens": 0}
    answers = {
        "/runtime/runs": [{"id": "1"}],
        "/runtime/runs/1": {"steps": [{"state": "completed", "receipt": receipt}]},
        "/plan/tasks": [],
        "/tools/executions": [],
        "/usage": {"charged_tokens": 10},
        "/runtime/messages": [],
    }
    desk = type("Desk", (), {"call": lambda self, method, path: answers[path]})()
    found = benchmark.measure(desk, benchmark.MISSIONS["human"], 0, 1.0)
    assert found["input_tokens"] is None and found["output_tokens"] == 5
    assert found["steps_without_counts"] == 1
    assert benchmark.counted([], "input_tokens") is None, "No step is not zero tokens."
