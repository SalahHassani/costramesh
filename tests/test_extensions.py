"""Extensions (M124): a file without code that the owner installs by its SHA-256."""

import json
from pathlib import Path

import pytest
from test_membership import create, key_join

SHIPPED = sorted(
    Path(__file__).parents[1].joinpath("examples/extensions").glob("*.json")
)
TEXT = SHIPPED[0].read_text()


@pytest.fixture
def room(client):
    made = create(client, "Ada")
    with client.websocket_connect("/stream") as socket:
        boss = key_join(socket, made, "Ada", made["api_key"], True)[0]
        yield client, made, {**boss, "X-Owner": made["owner"]}


def show(client, who, text):
    return client.post("/extensions/preview", json={"text": text}, headers=who)


def install(client, who, text, sha=None):
    sha = sha or show(client, who, text).json()["sha256"]
    return client.put("/extensions", json={"text": text, "sha256": sha}, headers=who)


def test_the_three_shipped_ones_install_and_remove(room):
    client, _made, boss = room
    assert len(SHIPPED) == 3
    for path in SHIPPED:
        assert install(client, boss, path.read_text()).status_code == 200, path
    found = client.get("/extensions", headers=boss).json()
    assert [e["id"] for e in found["installed"]] == [p.stem for p in SHIPPED]
    keys = {t["key"] for t in client.get("/templates", headers=boss).json()}
    assert "x-build-and-check-change" in keys
    assert client.delete("/extensions/build-and-check", headers=boss).status_code == 200
    keys = {t["key"] for t in client.get("/templates", headers=boss).json()}
    assert "x-build-and-check-change" not in keys


def test_what_was_shown_is_what_installs(room):
    client, _made, boss = room
    shown = show(client, boss, TEXT).json()
    other = TEXT.replace('"1.0"', '"1.1"')
    assert install(client, boss, other, shown["sha256"]).status_code == 409
    assert install(client, boss, TEXT).status_code == 200
    assert show(client, boss, other).json()["replaces"] == "1.0"


def test_unknown_fields_keys_and_two_commands_are_refused(room):
    client, made, boss = room
    body = json.loads(TEXT)
    assert show(client, boss, json.dumps({**body, "run": "x"})).status_code == 422
    assert (
        show(client, boss, json.dumps({**body, "title": made["api_key"]})).status_code
        == 422
    )
    assert show(client, boss, "[" * 5000).status_code == 422
    assert install(client, boss, TEXT).status_code == 200
    again = json.dumps({**body, "id": "another"})
    assert show(client, boss, again).status_code == 409


def test_only_the_owner_of_this_room_installs(room):
    client, _made, boss = room
    other = create(client, "Bo")
    worker = client.post(
        "/keys", json={"name": "bo", "role": "worker", "human": True}, headers=boss
    ).json()["api_key"]
    with client.websocket_connect("/stream") as socket:
        bo = key_join(socket, _made, "bo", worker, True)[0]
        assert show(client, {**bo, "X-Owner": _made["owner"]}, TEXT).status_code == 403
        assert client.delete("/extensions/x", headers=bo).status_code == 403
    assert show(client, {**boss, "X-Owner": other["owner"]}, TEXT).status_code == 403
