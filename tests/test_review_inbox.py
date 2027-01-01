"""One place for every decision: what waits, who may decide, and what was decided."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from fastapi import HTTPException
from test_control_room import desk, get, waiting  # noqa: F401
from test_membership import apply, key_join

import server
from security import outbound as outbound_module
from security import plugins
from web import notify


@contextmanager
def outbound(client, headers, room):
    """A second member who has asked to send one request outside."""
    owner = {**headers, "X-Owner": room["owner"]}
    asked = apply(client, room, "Brook")
    client.post(
        f"/membership/requests/{asked['id']}",
        headers=headers,
        json={"action": "approve", "role": "worker"},
    ).raise_for_status()
    key = asked["api_key"]
    with client.websocket_connect("/stream") as ws:
        member, _ = key_join(ws, room, "Brook", key, True)
        data = {
            "version": 1,
            "enabled": True,
            "permissions": plugins.CATALOG["github"]["permissions"],
        }
        client.put("/plugins/github", headers=owner, json=data).raise_for_status()
        body = {"params": {"repo": "test/demo"}, "reason": "Check the licence"}

        def ask():
            answer = client.post("/outbound", headers=member, json=body)
            return answer.raise_for_status().json()["id"]

        yield owner, member, ask


def test_an_external_request_waits_once_and_its_decision_is_kept(desk):  # noqa: F811
    client, headers, room = desk
    with outbound(client, headers, room) as (owner, member, ask):
        first = ask()
        assert ask() == first, "The same question must not wait twice."
        [item] = waiting(desk, "outbound")
        assert (item["ref"], item["who"], item["why"]) == (
            first,
            "Brook",
            "Check the licence",
        )
        assert item["security"] and "test/demo" in " ".join(item["resources"])
        assert item["mission"] == "Prepare the notes"
        # A member who is no coordinator neither sees it nor can decide it.
        assert not [
            one
            for one in client.get("/office/approvals", headers=member).json()
            if one["kind"] == "outbound"
        ]
        review = f"/outbound/{first}/review"
        refused = client.post(review, headers=member, json={"decision": "approve"})
        assert refused.status_code == 403

        client.post(
            review, headers=owner, json={"decision": "decline"}
        ).raise_for_status()
        assert not waiting(desk, "outbound")
        late = client.post(review, headers=owner, json={"decision": "approve"})
        assert late.status_code == 409
        [done] = [
            one for one in get(desk, "/decisions") if one["kind"] == "outbound.declined"
        ]
        assert done["by"] == "Owner" and done["label"] == "Declined an external request"
        assert ask() != first, "A decided request may be asked again."


def test_two_decisions_at_once_leave_one(desk):  # noqa: F811
    client, headers, room = desk
    asked = apply(client, room, "Mia")

    def decide(action):
        return client.post(
            f"/membership/requests/{asked['id']}",
            headers=headers,
            json={"action": action, "role": "worker"},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(decide, ["approve", "reject"]))
    assert codes.count(200) == 1
    kinds = [one["kind"] for one in get(desk, "/decisions")]
    assert len([kind for kind in kinds if kind.startswith("membership.")]) == 1


def test_a_plan_decision_is_in_the_history_with_the_person(desk):  # noqa: F811
    client, headers, _room = desk
    step = {"key": "one", "title": "One", "instructions": "Write", "criteria": "Done"}
    plan = {"key": "plan-1", "rationale": "Two steps", "tasks": [step]}
    made = client.post("/plan/proposals", headers=headers, json=plan)
    made.raise_for_status()
    [item] = waiting(desk, "plan")
    client.post(
        f"/plan/proposals/{item['ref']}",
        headers=headers,
        json={"action": "reject"},
    ).raise_for_status()
    [done] = [one for one in get(desk, "/decisions") if one["kind"] == "plan.rejected"]
    assert done["by"] == "Owner" and done["at"]
    with server.store.connect() as db:
        assert not [
            row for row in db.execute(notify.WAITING).fetchall() if "plan:" in row[0]
        ]


def test_a_used_request_says_whether_it_worked(desk, monkeypatch):  # noqa: F811
    client, headers, room = desk
    with outbound(client, headers, room) as (owner, member, ask):

        def send(answer):
            rid = ask()
            client.post(
                f"/outbound/{rid}/review", headers=owner, json={"decision": "approve"}
            ).raise_for_status()
            monkeypatch.setattr(outbound_module, "lookup_repo", answer)
            client.post(f"/outbound/{rid}/execute", headers=member)
            listed = client.get("/outbound", headers=member).json()["requests"]
            return next(one for one in listed if one["id"] == rid)

        def refused(_body):
            raise HTTPException(502, "Public repository unavailable.")

        done = send(refused)
        assert (done["state"], done["outcome"]) == ("used", "failed")
        assert done["problem"] == "Public repository unavailable."
        assert send(lambda _body: {"full_name": "test/demo"})["outcome"] == "succeeded"

        # Access that ends while the request runs does not hide its answer or outcome.
        def leaves(_body):
            with server.store.owner() as db:
                db.execute("delete from api_sessions where name='Brook'")
            return {"full_name": "test/demo"}

        rid = ask()
        client.post(
            f"/outbound/{rid}/review", headers=owner, json={"decision": "approve"}
        ).raise_for_status()
        monkeypatch.setattr(outbound_module, "lookup_repo", leaves)
        answer = client.post(f"/outbound/{rid}/execute", headers=member)
        assert answer.status_code == 200 and answer.json()["full_name"] == "test/demo"
        assert client.get("/outbound", headers=member).status_code == 401
        listed = client.get("/outbound", headers=owner).json()["requests"]
        assert [one["outcome"] for one in listed if one["id"] == rid] == ["succeeded"]


def test_only_a_refusal_or_no_connection_is_surely_a_failure():
    def status(code):
        request = httpx.Request("POST", "https://provider.example")
        return httpx.HTTPStatusError(
            "no", request=request, response=httpx.Response(code, request=request)
        )

    sure = [status(401), status(429), httpx.ConnectError("x"), httpx.ConnectTimeout("")]
    unsure = [status(500), status(504), httpx.ReadTimeout("x"), KeyError("id"), None]
    assert all(map(outbound_module.turned_away, sure))
    assert not any(map(outbound_module.turned_away, unsure))
