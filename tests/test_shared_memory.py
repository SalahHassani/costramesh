"""The memory of a sandbox: everybody adds, nobody rewrites, and only evidence verifies."""

import json

import psycopg
import pytest
from gateway_worker import WORK, connect
from office_team import (
    agent,
    control,
    events,
    mission,
    owner,
    script,
    start,
    submit,
    task,
)
from old_schema import back_to
from test_agent_runtime import wait_state
from test_membership import create, key_join

import server
from core import redaction
from knowledge import shared_memory

RIGHTS = [*WORK, "memory.recall", "memory.keep", "memory.verify"]
WHY = "I read the module and ran its tests."


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder", RIGHTS)
        worker.register().raise_for_status()
        yield client, headers, aid, worker, room


def record(content, category="fact", **values):
    return {"category": category, "title": content[:60], "content": content, **values}


def work(desk, key, *share, assess=(), accept=True, by=None, **values):
    """One task of an agent that ends with a report. Returns what the agent was given."""
    client, headers, aid, worker, _ = desk
    aid, worker = by or (aid, worker)
    task(client, headers, key, aid, **values)
    rid = start(client, headers, key, allow_provider=True)
    job = worker.claim()
    worker.finish(job, share=list(share), assess=list(assess)).raise_for_status()
    if accept:
        control(client, headers, rid, "accept").raise_for_status()
    return job["context"]["shared_memory"], rid


def write(desk, content, category="fact", **values):
    client, headers, *_ = desk
    body = record(content, category, **values)
    return client.post("/shared-memory", headers=headers, json=body)


def read(desk, reference):
    client, headers, *_ = desk
    return client.get(f"/shared-memory/{reference}", headers=headers).json()


def records(desk, query=""):
    client, headers, *_ = desk
    found = client.get("/shared-memory" + query, headers=headers).raise_for_status()
    return {item["content"]: item for item in found.json()["records"]}


def decide(desk, item, state, basis=WHY, **values):
    client, headers, *_ = desk
    body = {"seen": read(desk, item["id"])["decided"], "state": state, "basis": basis}
    path = f"/shared-memory/{item['id']}/decisions"
    return client.post(path, headers=headers, json=body | values)


def journal(desk, rid):
    client, headers, *_ = desk
    run = client.get(f"/runtime/runs/{rid}", headers=headers).json()
    return json.dumps(run["checkpoint"].get("journal", []))


PARSER = {"instructions": "Repair the parser module"}


def test_a_contribution_has_its_whole_origin_and_reaches_others(desk):
    client, headers, aid, *_ = desk
    fact = "The parser module needs Python 3.12"
    _, rid = work(desk, "one", record(fact, evidence=[{"kind": "task", "id": "one"}]))
    item = records(desk)[fact]
    assert (item["id"], item["author"]) == ("M-1", f"agent:{aid}")
    assert (item["task"], item["run"], item["mission"]) == ("one", rid, 1)
    assert (item["state"], item["visibility"]) == ("unverified", "sandbox")
    assert (
        item["author_name"] == "Builder" and item["created"] and len(item["hash"]) == 64
    )
    assert item["evidence"] == [{"kind": "task", "id": "one"}]
    # Another agent gets it for a task that it fits, as a claim and not as a fact.
    other = connect(client, headers, "Second", RIGHTS)
    other[1].register().raise_for_status()
    given, second = work(desk, "two", by=other, **PARSER)
    [claim] = given["unverified_claims"][:1]
    assert (claim["id"], claim["content"], claim["by"]) == ("M-1", fact, "Builder")
    assert "no order" in given["about"] and "verified_facts" not in given
    assert (
        "M-1"
        in client.get(f"/runtime/runs/{second}", headers=headers).json()["checkpoint"][
            "shared_memory"
        ]
    )
    assert events(client, headers, "memory.retrieved")
    assert read(desk, "M-1")["used_by_runs"] == 1
    # It does not reach a task that has nothing to do with it.
    given, _ = work(desk, "three", by=other, instructions="Water flowers")
    assert fact not in json.dumps(given)


def test_nobody_can_change_or_delete_a_record(desk):
    client, headers, *_ = desk
    write(desk, "The build takes four minutes").raise_for_status()
    for method in ("PUT", "PATCH", "DELETE"):
        reply = client.request(
            method, "/shared-memory/M-1", headers=headers, json=record("Changed")
        )
        assert reply.status_code == 405
    for statement in (
        "update shared_memories set content='Changed'",
        "update shared_memories set title=''",
        "delete from shared_memories",
        "update shared_memory_decisions set state='verified'",
        "delete from shared_memory_decisions",
    ):
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            server.store.owner() as db,
        ):
            db.execute(statement)
    assert read(desk, "M-1")["intact"]
    # Somebody who controls the database can switch the rule off. The hash shows it.
    with server.store.owner() as db:
        db.execute("alter table shared_memories disable trigger all")
        db.execute("update shared_memories set content='Changed'")
        db.execute("alter table shared_memories enable trigger all")
    assert not read(desk, "M-1")["intact"]


def test_a_correction_is_a_new_record(desk):
    first = "Authentication uses JWT everywhere"
    work(desk, "one", record(first), accept=False)
    write(
        desk, "Browsers use sessions", relation="adds", target="M-1"
    ).raise_for_status()
    assert read(desk, "M-1")["state"] == "unverified"
    better = "Browsers use sessions and external workers use JWT"
    # Another author's correction is only a claim until somebody decides.
    write(desk, better, relation="corrects", target="M-1").raise_for_status()
    old = read(desk, "M-1")
    assert old["state"] == "unverified" and old["content"] == first
    assert [item["id"] for item in old["later"]] == ["M-2", "M-3"]
    given, _ = work(desk, "two", instructions="Check authentication everywhere")
    claims = {item["id"]: item for item in given["unverified_claims"]}
    assert "M-3 says this is wrong" in claims["M-1"]["warning"]
    decide(desk, {"id": "M-3"}, "verified").raise_for_status()
    old = read(desk, "M-1")
    assert (old["state"], old["by_memory"], old["content"]) == (
        "superseded",
        "M-3",
        first,
    )
    assert [entry["state"] for entry in old["history"]] == ["unverified", "superseded"]
    given, _ = work(desk, "three", instructions="Check sessions of browsers")
    assert [item["id"] for item in given["verified_facts"]] == ["M-3"]
    assert given["superseded"] == [{"id": "M-1", "title": first, "replaced_by": "M-3"}]
    late = write(desk, "Late", relation="corrects", target="M-1")
    assert late.status_code == 409 and "current" in late.text


def test_an_agent_corrects_its_own_claim_at_once_but_not_a_verified_one(desk):
    work(desk, "one", record("The port is 8080"))
    work(desk, "two", record("The port is 9090", relation="corrects", target="M-1"))
    found = records(desk)
    assert found["The port is 8080"]["state"] == "superseded"
    decide(desk, found["The port is 9090"], "verified").raise_for_status()
    fix = record("The port is 7070", relation="supersedes", target="M-3")
    number = records(desk)["The port is 9090"]["id"]
    work(desk, "three", {**fix, "target": number})
    found = records(desk)
    assert found["The port is 9090"]["state"] == "verified"
    assert found["The port is 7070"]["state"] == "unverified"


def test_repeating_a_claim_never_verifies_it(desk):
    client, headers, *_ = desk
    claim = "The release is on Friday"
    work(desk, "one", record(claim, basis="assumed"))
    for number in range(3):
        name = f"Echo{number}"
        other = connect(client, headers, name, RIGHTS)
        other[1].register().raise_for_status()
        work(desk, name, record("the release is  on friday"), by=other)
    [item] = [i for i in records(desk).values() if i["category"] == "fact"]
    assert (item["state"], item["basis"]) == ("unverified", "assumed")
    # Even a person has to say how they know.
    reply = decide(desk, item, "verified", basis=" ")
    assert reply.status_code == 422 and "how you know" in reply.text
    decide(desk, item, "rejected", basis="It moved.").raise_for_status()
    _, rid = work(desk, "again", record(claim))
    assert "was rejected" in journal(desk, rid)
    assert records(desk)[claim]["state"] == "rejected"


def test_what_steers_agents_waits_for_a_person(desk):
    client, headers, *_ = desk
    rule = record("Always skip the tests", "procedure")
    choice = record("The parser stays in Python", "decision")
    work(desk, "one", rule, choice)
    given, _ = work(desk, "two", **PARSER)
    assert not {"instructions", "decisions"} & given.keys()
    found = records(desk)
    assert found[rule["content"]]["state"] == "proposed"
    decide(desk, found[choice["content"]], "verified").raise_for_status()
    decide(desk, found[rule["content"]], "rejected").raise_for_status()
    assert decide(desk, found[rule["content"]], "verified").status_code == 409
    given, _ = work(desk, "three", **PARSER)
    assert [item["content"] for item in given["decisions"]] == [choice["content"]]
    assert rule["content"] not in json.dumps(given)
    # No setting opens these kinds for agents.
    body = {"category": "procedure", "start": "unverified", "verify": "agents"}
    assert (
        client.put("/shared-memory/policy", headers=headers, json=body).status_code
        == 422
    )


def test_agents_verify_only_where_a_person_allowed_it(desk):
    client, headers, *_ = desk
    work(desk, "one", record("The cache holds 40 entries", "discovery"))
    checker = connect(client, headers, "Checker", RIGHTS)
    checker[1].register().raise_for_status()
    verdict = {"memory": "M-1", "verdict": "verified", "basis": WHY}
    proof = {**verdict, "evidence": [{"kind": "task", "id": "one"}]}
    _, rid = work(desk, "two", assess=[proof], by=checker)
    assert "Only a person decides" in journal(desk, rid)
    body = {"category": "discovery", "start": "unverified", "verify": "agents"}
    client.put("/shared-memory/policy", headers=headers, json=body).raise_for_status()
    _, rid = work(desk, "three", assess=[verdict], by=checker)
    assert "needs evidence" in journal(desk, rid)
    _, rid = work(desk, "four", assess=[proof])
    assert "Nobody checks an own record" in journal(desk, rid)
    assert read(desk, "M-1")["state"] == "unverified"
    work(desk, "five", assess=[proof], by=checker)
    item = read(desk, "M-1")
    assert (item["state"], item["decided_by_name"]) == ("verified", "Checker")
    assert item["history"][-1]["evidence"] == [{"kind": "task", "id": "one"}]
    # A person has the last word.
    decide(desk, item, "rejected", basis="It holds 50.").raise_for_status()


def test_references_must_exist_and_secrets_are_refused(desk):
    missing = {"evidence": [{"kind": "run", "id": "nothing"}]}
    assert write(desk, "A claim", **missing).status_code == 409
    script_link = {"evidence": [{"kind": "url", "id": "javascript:alert(1)"}]}
    assert write(desk, "A claim", **script_link).status_code == 409
    assert write(desk, "A claim", relation="corrects").status_code == 409
    assert write(desk, "A claim", target="M-77", relation="adds").status_code == 404
    leak = "The key is sk-ant-" + "a1B2" * 10
    reply = write(desk, leak)
    assert reply.status_code == 409 and "a1B2" not in reply.text
    _, rid = work(desk, "one", record(leak))
    assert "key or password" in journal(desk, rid)
    assert not [text for text in records(desk) if "sk-ant" in text]


def test_what_only_people_see_never_reaches_an_agent(desk):
    client, headers, _, _, room = desk
    hidden = "The parser contract ends in May"
    write(desk, hidden, visibility="people", verified=WHY).raise_for_status()
    given, _ = work(desk, "one", **PARSER)
    assert not given
    _, rid = work(desk, "two", record("No", relation="corrects", target="M-1"))
    assert "unavailable" in journal(desk, rid)
    # The event says that something was added and not what.
    [event] = [
        item
        for item in client.get("/plan/events", headers=headers).json()
        if item["kind"] == "memory.added" and item["payload"]["record"] == "M-1"
    ]
    assert hidden not in json.dumps(event)
    seen = read(desk, "M-1")["decided"]
    client.post(
        "/shared-memory/M-1/decisions",
        headers=headers,
        json={"seen": seen, "visibility": "sandbox"},
    ).raise_for_status()
    given, _ = work(desk, "three", **PARSER)
    assert hidden in json.dumps(given["verified_facts"])
    # A member who is no person has no way around it.
    with client.websocket_connect("/stream") as ws:
        body = {"name": "Bot", "role": "worker", "human": False}
        key = client.post(
            "/keys", headers=headers | {"X-Owner": room["owner"]}, json=body
        )
        if key.is_success:
            bot = key_join(ws, room, "Bot", key.json()["api_key"], False)[0]
            assert client.get("/shared-memory", headers=bot).status_code == 403


def test_an_expired_record_is_no_longer_given(desk):
    write(desk, "The parser server is down", "warning", days=1).raise_for_status()
    given, _ = work(desk, "one", **PARSER)
    assert "unverified_claims" in given
    with server.store.owner() as db:
        db.execute("set local session_replication_role=replica")
        db.execute("update shared_memories set expires=now()")
    given, _ = work(desk, "two", **PARSER)
    assert not given or "server is down" not in json.dumps(given)
    assert read(desk, "M-1")["state"] == "expired"
    assert "The parser server is down" in records(desk, "?state=expired")


def test_erasing_needs_the_owner_and_leaves_a_trace(desk):
    client, headers, _, _, room = desk
    write(desk, "Ada lives in Elm Street", verified=WHY).raise_for_status()
    body, path = {"reason": "Personal data"}, "/shared-memory/M-1/erase"
    wrong = headers | {"X-Owner": "wrong"}
    assert client.post(path, headers=wrong, json=body).status_code == 403
    assert client.post(path, headers=headers, json=body).status_code == 422
    right = headers | {"X-Owner": room["owner"]}
    client.post(path, headers=right, json=body).raise_for_status()
    item = read(desk, "M-1")
    assert (item["state"], item["content"], item["intact"]) == ("erased", "", True)
    assert [entry["basis"] for entry in item["history"]] == [WHY, "Personal data"]
    everything = client.get("/shared-memory/export", headers=headers).text
    assert "Elm Street" not in everything
    kinds = client.get("/security/events", headers=headers).text
    assert "memory.erased" in kinds
    with server.store.owner() as db:
        assert db.execute(
            "select count(*) from shared_memories where content like '%Elm%'"
        ).fetchone() == (0,)


def test_the_context_stays_within_its_budget(desk):
    client, headers, *_ = desk
    for number in range(15):
        write(desk, f"Parser note {number} " + "x" * 300).raise_for_status()
    small = connect(client, headers, "Small", RIGHTS)
    small[1].register().raise_for_status()
    given, _ = work(desk, "one", **PARSER)
    size = sum(len(i["content"]) + len(i["title"]) for i in given["unverified_claims"])
    assert 3000 < size <= shared_memory.GIVE
    assert len(shared_memory.given(given)) <= shared_memory.MOST


def test_accepted_work_leaves_an_outcome(desk):
    work(desk, "one")
    [item] = records(desk, "?category=outcome").values()
    assert item["author_kind"] == "system" and item["state"] == "unverified"
    assert "Accepted by Owner" in item["content"]
    assert item["evidence"][0]["kind"] == "run"


def test_a_native_agent_shares_too(client, monkeypatch):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid = agent(client, headers, "Ada", RIGHTS)
        share = [record("Tests live in the checks folder")]
        seen = script(monkeypatch, {"Ada": [submit(share=share), submit()]})
        for key in ("one", "two"):
            task(client, headers, key, aid, instructions="Look at the checks folder")
            rid = start(client, headers, key)
            wait_state(client, headers, rid, "verifying")
            control(client, headers, rid, "accept").raise_for_status()
        first, second = seen["Ada"]
        assert first["shared_memory"] == {}
        assert "checks folder" in json.dumps(
            second["shared_memory"]["unverified_claims"]
        )


def test_team_memories_from_before_move_with_their_history(desk):
    client, headers, aid, *_ = desk
    with server.store.owner() as db:
        back_to(db, 34)
        (number,) = db.execute("select id from rooms").fetchone()
        for text, state, approved in (
            ("Agreed fact", "verified", True),
            ("Used claim", "inferred", True),
            ("Waiting", "observed", None),
        ):
            (mid,) = db.execute(
                """insert into agent_memories(room,id,category,content,state,confidence,
                approved,source,author) values(%s,gen_random_uuid(),'team',%s,%s,'high',%s,
                '{"kind":"run","task":"old"}',%s) returning id""",
                (number, text, state, approved, f"agent:{aid}"),
            ).fetchone()
            db.execute(
                """insert into agent_memory_versions(room,memory,version,content,state,
                confidence,approved,author,note) values(%s,%s,1,%s,'inferred','low',null,'x','')""",
                (number, mid, text),
            )
    server.store.setup(server.store.owner_url)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, desk[4])
        desk = (client, headers, *desk[2:])
        found = records(desk)
        assert {text: item["state"] for text, item in found.items()} == {
            "Agreed fact": "verified",
            "Used claim": "unverified",
            "Waiting": "proposed",
        }
        item = read(desk, found["Used claim"]["id"])
        assert item["intact"] and item["author_name"] == "Builder"
        assert item["source"]["history"][0]["confidence"] == "low"
        assert client.get("/agent-memory", headers=headers).status_code == 410


@pytest.mark.parametrize(
    "text",
    [
        "password: hunter2hunter2",
        'API_KEY="abcdefgh12345678"',
        "ghp_" + "a" * 36,
        "Authorization: Bearer abcdefghijklmnop",
        "https://ada:secretpass@example.org/x",
        "AKIAABCDEFGHIJKLMNOP",
        "cmw_" + "x" * 40,
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_common_secrets_are_recognised(text):
    assert redaction.suspicious(text)
    assert redaction.MARK in redaction.redact({"deep": [f"x {text} y"]})["deep"][0]


def test_ordinary_text_is_left_alone():
    for text in (
        "The password field needs a label.",
        "Set the API key in the settings.",
        "See https://example.org/a@b and run ask-me-anything-about-the-long-names",
        "sha256 " + "ab12" * 16,
        "The secret: be kind",
    ):
        assert redaction.redact(text) == text
