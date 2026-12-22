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
