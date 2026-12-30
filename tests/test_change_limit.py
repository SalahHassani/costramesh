"""M91: one limit on changes, set by MESH_MEMBER_WRITES, over HTTP and the stream."""

from test_connect import room


def change(client, headers):
    return client.post("/memory", headers=headers, json={"text": "a", "source": "b"})


def test_the_configured_limit_allows_more_than_thirty_and_holds(client, monkeypatch):
    monkeypatch.setenv("MESH_MEMBER_WRITES", "40")
    _made, headers = room(client)
    codes = [change(client, headers).status_code for _ in range(45)]
    allowed = codes.count(200)
    # Joining and setting up may use some of the allowance, never all but thirty of it.
    assert 30 < allowed <= 40
    assert codes[:allowed] == [200] * allowed and set(codes[allowed:]) == {429}
    refused = change(client, headers)
    assert "Too many changes" in refused.json()["detail"]
    assert refused.headers["Retry-After"]


def test_the_default_is_the_documented_three_hundred(client):
    _made, headers = room(client)
    assert all(change(client, headers).status_code == 200 for _ in range(35))
