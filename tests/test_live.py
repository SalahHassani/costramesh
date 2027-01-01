"""M128: what is going on is read from what is recorded."""

from test_membership import create, key_join
from test_planning import spec
from test_team_plan import propose, team


def live(client, who):
    return client.get("/live", headers=who).json()


def test_a_mission_is_followed_and_keeps_its_results(client):
    with team(client, 1) as (ada, [(bot, _aid)]):
        tasks = [spec("a"), spec("b", depends_on=["a"]), spec("c", depends_on=["b"])]
        for task in tasks:
            task["inputs"] = "provisional"
        propose(client, ada, tasks).raise_for_status()
        [proposal] = client.get("/plan/proposals", headers=ada).json()
        client.post(
            f"/plan/proposals/{proposal['id']}",
            headers=ada,
            json={"action": "accept"},
        ).raise_for_status()
        # A silent agent is not shown as working.
        assert [a["state"] for a in live(client, ada)["agents"]] == ["waiting"]
        for key, outcome in (("a", "completed"), ("b", "failed")):
            work = client.post(f"/plan/claim?key={key}", headers=bot).json()
            assert live(client, ada)["agents"][0]["state"] == "working"
            client.post("/notes", headers=bot, json={"text": f"Doing {key}"})
            client.post(
                f"/plan/tasks/{key}/result",
                headers=bot,
                json={"lease": work["lease"], "outcome": outcome, "result": key},
            ).raise_for_status()
        found = live(client, ada)
        assert [s["state"] for s in found["plan"]] == ["completed", "failed", "waiting"]
        assert found["plan"][0]["result"] == "a"
        assert found["agents"][0]["note"]["text"] == "Doing b"
        # Reading again, as after a reconnect, gives the same in the same order.
        assert live(client, ada) == found


def test_private_agents_hidden_notes_limited(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as worker,
    ):
        ada, _ = key_join(owner, room, "Owner", room["api_key"], True)
        key = client.post(
            "/keys", json={"name": "Bot"}, headers={**ada, "X-Owner": room["owner"]}
        ).json()["api_key"]
        bot, _ = key_join(worker, room, "Bot", key, False)
        client.post(
            "/agents",
            headers=ada,
            json={"name": "Secret", "provider": "external", "shared": False},
        ).raise_for_status()
        assert [a["name"] for a in live(client, bot)["agents"]] == ["Bot"]
        assert "Secret" in [a["name"] for a in live(client, ada)["agents"]]
        assert (
            client.post("/notes", headers=bot, json={"text": "x" * 501}).status_code
            == 422
        )
        answers = [
            client.post("/notes", headers=bot, json={"text": "step"}).status_code
            for _ in range(31)
        ]
        assert answers == [200] * 30 + [429]
        # A restricted file is named only to who may read it.
        before = client.get("/messages", headers=ada).json()
        made = client.post(
            "/files",
            content=b"s",
            headers={**ada, "X-Filename": "secret.txt", "X-Restricted": "true"},
        ).json()
        assert client.get("/messages", headers=ada).json() == before
        assert made["id"] not in str(live(client, bot))
        assert "secret.txt" not in str(live(client, bot))
