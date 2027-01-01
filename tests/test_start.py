"""Start with a goal (M121): the goal names the sandbox and is the mission's objective."""

import pytest
from test_membership import key_join

import server

GOAL = "Publish the garden notice\nBring the two dates into one."


def create(client, **body):
    made = client.post("/sandboxes", json={"name": "Ada", "security": "key", **body})
    return made


@pytest.fixture
def page(client):
    """Open pages. Their authorization holds only while they are open."""
    sockets = []

    def open_page(made, name="Ada", key=None):
        socket = client.websocket_connect("/stream").__enter__()
        sockets.append(socket)
        return key_join(socket, made, name, key or made["api_key"], True)[0]

    yield open_page
    for socket in reversed(sockets):
        socket.__exit__(None, None, None)


def test_goal_is_title_and_objective(client, page):
    made = create(client, goal=GOAL).json()
    ada = page(made)
    assert client.get("/sandbox", headers=ada).json() == {
        "title": "Publish the garden notice"
    }
    assert client.get("/plan/mission", headers=ada).json()["objective"] == GOAL
    renamed = client.put("/sandbox", json={"title": "Notice"}, headers=ada)
    assert renamed.json() == {"title": "Notice"}
    assert client.get("/sandbox", headers=ada).json() == {"title": "Notice"}


def test_without_a_goal_it_is_untitled(client, page):
    made = create(client).json()
    assert client.get("/sandbox", headers=page(made)).json() == {"title": "Untitled"}


def test_a_worker_cannot_rename_and_a_key_is_refused(client, page):
    made = create(client, goal="Plan").json()
    ada = page(made)
    issued = client.post(
        "/keys",
        json={"name": "bo", "role": "worker", "human": True},
        headers={**ada, "X-Owner": made["owner"]},
    ).json()
    bo = page(made, "bo", issued["api_key"])
    assert client.put("/sandbox", json={"title": "Mine"}, headers=bo).status_code == 403
    secret = "use " + issued["api_key"]
    assert (
        client.put("/sandbox", json={"title": secret[:80]}, headers=ada).status_code
        == 422
    )
    with server.store.connect() as db:
        before = db.execute("select count(*) from rooms").fetchone()
    assert create(client, goal=secret).status_code == 422
    with server.store.connect() as db:
        assert db.execute("select count(*) from rooms").fetchone() == before


def test_the_example_can_still_run_in_a_sandbox_with_a_goal(client, page):
    made = create(client, goal="Try it").json()
    ada = page(made)
    assert client.get("/example", headers=ada).json()["available"]
    assert client.post("/example/start", headers=ada).json()["started"]
    assert client.get("/sandbox", headers=ada).json() == {"title": "Try it"}


def upload(client, who, name, data):
    made = client.post("/files", headers={**who, "X-Filename": name}, content=data)
    return {"id": made.json()["id"], "version": made.json()["version"]}


def test_a_file_alone_is_a_goal_and_its_version_is_kept(client, page):
    made = create(client).json()
    ada = page(made)
    first = upload(client, ada, "brief.pdf", b"%PDF one")
    noted = client.post("/sandbox/goal", json={"files": [first]}, headers=ada)
    assert noted.json() == {"title": "brief.pdf"}
    mission = client.get("/plan/mission", headers=ada).json()
    assert mission["objective"] == "The goal is in: brief.pdf"
    assert mission["goal_files"] == [{**first, "name": "brief.pdf"}]
    # Saving the objective again keeps the files.
    client.put(
        "/plan/mission",
        json={"revision": mission["revision"], "objective": "Read the brief"},
        headers=ada,
    )
    assert client.get("/plan/mission", headers=ada).json()["goal_files"]
    gone = client.post(
        "/sandbox/goal",
        json={"files": [{"id": first["id"], "version": 9}]},
        headers=ada,
    )
    assert gone.status_code == 404
