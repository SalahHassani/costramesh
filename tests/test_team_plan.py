"""M127: the team shares out the work by role."""

from contextlib import contextmanager

import pytest
from test_membership import create, key_join
from test_planning import spec


@contextmanager
def team(client, count, rights=("task.plan", "task.execute")):
    """A sandbox with a coordinator and this many agents, each on its own key."""
    room = create(client)
    with client.websocket_connect("/stream") as owner:
        ada, _ = key_join(owner, room, "Owner", room["api_key"], True)
        sockets, bots = [], []
        try:
            for number in range(count):
                name = f"Bot{number}"
                key = client.post(
                    "/keys",
                    json={"name": name},
                    headers={**ada, "X-Owner": room["owner"]},
                ).json()["api_key"]
                socket = client.websocket_connect("/stream")
                sockets.append(socket)
                auth, _ = key_join(socket.__enter__(), room, name, key, False)
                agent = client.post(
                    "/agents",
                    headers=ada,
                    json={
                        "name": name,
                        "provider": "external",
                        "shared": True,
                        "permissions": list(rights),
                    },
                ).json()
                client.put(
                    f"/agents/{agent['id']}/worker",
                    headers={**ada, "X-Worker-Key": key},
                    json={"name": name},
                ).raise_for_status()
                bots.append((auth, agent["id"]))
            client.put(
                "/plan/mission",
                headers=ada,
                json={"revision": 0, "objective": "Make a tool", "mode": "hybrid"},
            ).raise_for_status()
            yield ada, bots
        finally:
            for socket in sockets:
                socket.__exit__(None, None, None)


PLAN = [
    spec("design", role="design"),
    spec("build", role="build", depends_on=["design"]),
    spec("review", role="review", depends_on=["build"]),
]


def propose(client, who, tasks=PLAN):
    body = {"key": "plan", "rationale": "In steps", "tasks": tasks}
    return client.post("/plan/proposals", headers=who, json=body)


def seen(client, who):
    return client.get("/plan/team", headers=who).json()


def holders(plan):
    return {task["key"]: task["agent"] for task in plan["tasks"]}


@pytest.mark.parametrize("count", [1, 2, 4])
def test_a_goal_runs_to_a_result(client, count):
    with team(client, count) as (ada, bots):
        asked = client.post("/plan/work", headers=ada, json={"start": "self"}).json()
        assert asked["mode"] == "automatic" and asked["message"].startswith("@Bot0")
        assert propose(client, bots[0][0]).json()["state"] == "accepted"
        plan = seen(client, ada)
        held = holders(plan)
        assert None not in held.values()
        alone = [note for note in plan["notes"] if "independent" in note]
        assert bool(alone) == (count == 1)
        assert count == 1 or held["review"] != held["build"]
        auth = {agent: headers for headers, agent in bots}
        for key in ("design", "build", "review"):
            work = client.post(f"/plan/claim?key={key}", headers=auth[held[key]]).json()
            client.post(
                f"/plan/tasks/{key}/result",
                headers=auth[held[key]],
                json={
                    "lease": work["lease"],
                    "outcome": "completed",
                    "result": f"{key} done",
                },
            ).raise_for_status()
        tasks = client.get("/plan/tasks", headers=ada).json()
        assert [task["status"] for task in tasks] == ["completed"] * 3
        # Starting by itself accepts nothing.
        assert not any(task.get("accepted") for task in tasks)


def test_five_agents_and_nobody_able(client):
    with team(client, 5) as (ada, bots):
        odd = spec("odd", role="research", capabilities=["cobol"])
        assert propose(client, bots[0][0], [*PLAN, odd]).json()["state"] == "pending"
        [proposal] = client.get("/plan/proposals", headers=ada).json()
        client.post(
            f"/plan/proposals/{proposal['id']}",
            headers=ada,
            json={"action": "accept"},
        ).raise_for_status()
        plan = seen(client, ada)
        held = holders(plan)
        assert held["odd"] is None and any("Nobody" in n for n in plan["notes"])
        assert len({held["design"], held["build"], held["review"]}) == 3


def test_a_lost_agent_and_a_persons_choice(client):
    with team(client, 3) as (ada, bots):
        client.post("/plan/work", headers=ada, json={"start": "self"})
        propose(client, bots[0][0]).raise_for_status()
        held = holders(seen(client, ada))
        other = next(a for _h, a in bots if a != held["build"])
        client.post(
            "/plan/tasks/build/move", headers=ada, json={"agent": other}
        ).raise_for_status()
        client.post(
            "/plan/tasks/review/move", headers=ada, json={"person": "Owner"}
        ).raise_for_status()
        lost = held["design"]
        name = next(f"Bot{i}" for i, (_h, a) in enumerate(bots) if a == lost)
        client.delete(f"/agents/{lost}/worker", headers=ada).raise_for_status()
        after = seen(client, ada)
        assert holders(after)["design"] not in (None, lost), name
        assert holders(after)["build"] == other
        assert after["tasks"][2]["name"] == "Owner"
        bot = bots[0][0]
        assert (
            client.post(
                "/plan/tasks/build/move", headers=bot, json={"agent": lost}
            ).status_code
            == 403
        )


def test_asking_for_a_plan_gives_no_lasting_right(client):
    with team(client, 1, rights=["task.execute"]) as (ada, [(bot, _aid)]):
        assert propose(client, bot).status_code == 403
        client.post("/plan/work", headers=ada, json={}).raise_for_status()
        assert propose(client, bot).json()["state"] == "pending"
        [mission] = [client.get("/plan/mission", headers=ada).json()]
        client.put(
            "/plan/mission",
            headers=ada,
            json={
                "revision": mission["revision"],
                "objective": "Another goal",
                "mode": "hybrid",
            },
        ).raise_for_status()
        later = {"key": "later", "rationale": "x", "tasks": [spec("later")]}
        assert (
            client.post("/plan/proposals", headers=bot, json=later).status_code == 403
        )
