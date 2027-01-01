"""M118: how many agents work at once, and what two people cannot do twice."""

import time

import pytest
from fastapi.testclient import TestClient

import server
from agents import model_adapters
from examples import overhead, team_size


@pytest.mark.parametrize("lanes", [1, 4])
def test_the_built_in_worker_runs_as_many_agents_as_it_has_lanes(
    tmp_path, monkeypatch, lanes
):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "db"))
    monkeypatch.setenv("MESH_WORKER_LANES", str(lanes))
    calls: list[str] = []
    peak = team_size.Peak(overhead.scripted(calls), delay=4.0)
    monkeypatch.setattr(model_adapters, "complete", peak)
    with TestClient(server.app) as client:
        started = time.monotonic()
        overhead.run_scenario(client, agents=4, chain=False)
    assert peak.most == lanes
    assert time.monotonic() - started >= 4.0 * overhead.TASKS / lanes


@pytest.mark.parametrize("wrong", ["0", "9", "many"])
def test_a_wrong_number_of_lanes_stops_the_start(tmp_path, monkeypatch, wrong):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "db"))
    monkeypatch.setenv("MESH_WORKER_LANES", wrong)
    with pytest.raises(ValueError, match="MESH_WORKER_LANES"), TestClient(server.app):
        pass


def test_two_coordinators_at_once_start_and_accept_a_task_once(client, monkeypatch):
    monkeypatch.setattr(model_adapters, "complete", overhead.scripted([]))
    found = team_size.two_people(client)
    assert found == {"starts_that_made_a_run": 1, "accepts_that_counted": 1}
