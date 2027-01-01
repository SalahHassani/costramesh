"""Orchestration must not start to cost more model calls or much longer requests."""

import pytest

from agents import model_adapters
from examples import overhead

# Measured at about 2 KB per call. Twice that means something is sent that was not before.
MOST_BYTES = 4_500


@pytest.mark.parametrize("name", sorted(overhead.SCENARIOS))
def test_each_task_takes_one_call_of_bounded_size(client, monkeypatch, name):
    calls: list[str] = []
    monkeypatch.setattr(model_adapters, "complete", overhead.scripted(calls))
    found = overhead.measure(client, calls, **overhead.SCENARIOS[name])
    assert found["model_calls"] == found["tasks"] == overhead.TASKS
    assert found["largest_call_bytes"] < MOST_BYTES
    assert found["reusable_start_bytes"] > 0
    assert found["input_tokens"] is None, "Nothing was counted, so nothing is claimed."


def test_runs_under_other_conditions_are_not_compared():
    here = {"conditions": overhead.conditions(), "scenarios": {}}
    there = {**here, "conditions": {**here["conditions"], "processors": -1}}
    with pytest.raises(SystemExit, match="cannot be compared"):
        overhead.compare(there, here)
