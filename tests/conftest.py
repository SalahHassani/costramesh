import pytest
from fastapi.testclient import TestClient

import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "nested" / "db"))
    # Tests of attacks send hundreds of refused requests from one address.
    monkeypatch.setenv("MESH_REFUSED_PER_MINUTE", "100000")
    monkeypatch.setenv("MESH_OPEN_PER_MINUTE", "100000")
    with TestClient(server.app) as c:
        yield c
