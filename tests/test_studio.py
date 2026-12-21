from contextlib import ExitStack

import pytest

from test_room import key_join


@pytest.fixture
def team(client):
    with ExitStack() as stack:

        def join(room, name, key, human=False):
            ws = stack.enter_context(client.websocket_connect("/stream"))
            headers, _ = key_join(ws, room, name, key, human)
            return ws, headers

        def create():
            room = client.post(
                "/sandboxes", json={"security": "key", "name": "Admin"}
            ).json()
            ws, h = join(room, "Admin", room["api_key"], True)
            return room, ws, {**h, "X-Owner": room["owner"]}

        room, ws, owner = create()

        def issue(name, role):
            token = (
                client.post("/keys", headers=owner, json={"name": name, "role": role})
                .raise_for_status()
                .json()["api_key"]
            )
            return join(room, name, token)[1]

        yield ws, owner, issue("Ada", "worker"), issue("View", "observer"), create()[2]


def test_directory(client, team):
    _, owner, worker, observer, other = team
    path = "/studio/profiles"
    data = {"skills": ["Git", "git"], "description": "Testing", "consent": False}
    assert client.put(path, headers=worker, json=data).status_code == 422
    data["consent"] = True
    assert client.put(path, headers=worker, json=data).json()["skills"] == ["git"]
    assert client.get(path, headers=other).json() == []
    assert client.get(path, headers=observer).status_code == 403
    assert client.get(path + "?q=GIT", headers=owner).json()[0]["name"] == "Ada"
    client.delete(path, headers=worker).raise_for_status()
    assert client.get(path, headers=owner).json() == []
    client.put(path, headers=worker, json=data).raise_for_status()
    client.post("/keys/revoke", headers=owner, json={"name": "Ada"}).raise_for_status()
    assert client.get(path, headers=owner).json() == []
