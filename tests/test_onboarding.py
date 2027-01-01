"""A new sandbox shows the way to a first result, and an agent that cannot work says why,
whether a setting is wrong or something is only not running."""

import json

import office_team as team
from gateway_worker import connect
from test_control_room import desk  # noqa: F401
from test_membership import create

import server
from agents import diagnosis


def check(desk, aid):  # noqa: F811
    answer = desk[0].get(f"/agents/{aid}/check", headers=desk[1]).raise_for_status()
    return answer.json()


def add(client, headers, **profile):
    body = {"shared": True, "permissions": ["task.execute"], **profile}
    return client.post("/agents", headers=headers, json=body).raise_for_status().json()


def texts(found):
    return " ".join(item["text"] for item in found["findings"])


def test_a_new_sandbox_shows_the_steps_to_a_first_result(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, room)
        page = client.get("/office/overview", headers=headers).json()
        assert [step["done"] for step in page["setup"]] == [False] * 5
        aid = team.agent(client, headers, "Ada")
        team.mission(client, headers)
        team.task(client, headers, "one", aid)
        page = client.get("/office/overview", headers=headers).json()
        done = {step["step"]: step["done"] for step in page["setup"]}
        assert done["agent"] and done["mission"] and done["task"]
        assert not done["accepted"]


def test_a_missing_key_is_a_setting_and_saving_it_repairs_the_agent(desk):  # noqa: F811
    client, headers, _ = desk
    aid = add(client, headers, name="Ada", provider="openai", model="m")["id"]
    found = check(desk, aid)
    assert found["state"] == "misconfigured" and "No service key" in texts(found)
    secret = "synthetic-key-for-tests"
    client.put(
        f"/agents/{aid}/credential",
        headers={**headers, "X-Provider-Key": secret},
    ).raise_for_status()
    found = check(desk, aid)
    assert found["state"] == "ready" and not found["findings"]
    assert secret not in json.dumps(found)


def test_a_key_that_cannot_be_opened_says_how_to_recover(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    aid = add(client, headers, name="Ada", provider="openai", model="m")["id"]
    client.put(
        f"/agents/{aid}/credential",
        headers={**headers, "X-Provider-Key": "synthetic-key-for-tests"},
    ).raise_for_status()
    # Another vault key, as after a restore on a new computer.
    monkeypatch.setenv("MESH_VAULT_KEY", "A" * 43 + "=")
    found = check(desk, aid)
    assert "cannot be opened" in texts(found)
    assert "again" in found["findings"][0]["fix"]


def test_a_local_model_that_is_off_is_not_a_wrong_setting(desk, monkeypatch):  # noqa: F811
    client, headers, _ = desk
    aid = add(client, headers, name="Lu", provider="ollama", model="small")["id"]
    monkeypatch.setattr(diagnosis, "ollama_models", lambda: None)
    assert check(desk, aid)["state"] == "unavailable"
    monkeypatch.setattr(diagnosis, "ollama_models", lambda: ["other:latest"])
    found = check(desk, aid)
    assert found["state"] == "misconfigured" and "ollama pull" in str(found)
    monkeypatch.setattr(diagnosis, "ollama_models", lambda: ["small:latest"])
    assert check(desk, aid)["state"] == "ready"


def test_a_connected_program_that_is_off_is_unavailable(desk):  # noqa: F811
    client, headers, _ = desk
    bare = add(client, headers, name="Never", provider="external", tool="claude-code")
    found = check(desk, bare["id"])
    assert found["state"] == "misconfigured" and "never connected" in texts(found)
    aid, worker = connect(client, headers, "Builder")
    assert check(desk, aid)["state"] == "unavailable"
    worker.register().raise_for_status()
    assert check(desk, aid)["state"] == "ready"


def test_a_stored_setting_that_is_no_longer_valid_is_named_without_its_value(desk):  # noqa: F811
    client, headers, _ = desk
    aid = add(client, headers, name="Ada", provider="deterministic")["id"]
    with server.store.connect() as db:
        db.execute(
            """update agents set config=jsonb_set(config,'{token_budget}','"private"')
            where id=%s""",
            (aid,),
        )
        room = db.execute("select room from agents where id=%s", (aid,)).fetchone()[0]
        found = diagnosis.diagnose(db, room, aid)
    assert "token_budget" in texts(found) and "private" not in str(found)


def test_the_check_needs_a_member(desk):  # noqa: F811
    client, headers, _ = desk
    aid = add(client, headers, name="Ada", provider="deterministic")["id"]
    answer = client.get(f"/agents/{aid}/check", headers={"Authorization": "Bearer x"})
    assert answer.status_code == 401
