"""M105: a signed receipt of an accepted mission that an outsider can read and check."""

import hashlib
import json
import logging
import subprocess
import sys
import time
import uuid

import office_team as team
import pytest
from test_agent_runtime import wait_state
from test_membership import create, key_join

import server
from missions import receipts
from security import audit_chain

# Each of these is private or secret, and none may reach the public receipt.
RESULT = "PRIVATE-RESULT"
NOTE = "PRIVATE-NOTE"
CONSTRAINT = "PRIVATE-CONSTRAINT"
INSTRUCTIONS = "PRIVATE-INSTRUCTIONS"
KEY = "sk-ant-abcdefghijklmnopqrstuvwxyz0123"
EMAIL = "carol@example.com"
FOLDER = "/home/carol/project"
ADDRESS = "http://10.1.2.3:8080/internal"
HIDDEN = (RESULT, NOTE, CONSTRAINT, INSTRUCTIONS, KEY, EMAIL, FOLDER, ADDRESS)


def accepted(client, ws, monkeypatch, before=lambda room: None):
    """A sandbox whose mission was accepted, with private text all over it."""
    room = create(client)
    headers = team.owner(ws, room)
    team.mission(
        client,
        headers,
        objective=f"Fix the report for {EMAIL} in {FOLDER} at {ADDRESS} with {KEY}",
        constraints=CONSTRAINT,
    )
    ada = team.agent(client, headers, "Ada")
    team.task(client, headers, "notes", ada, instructions=INSTRUCTIONS)
    team.script(monkeypatch, {"Ada": [team.submit(RESULT)]})
    rid = team.start(client, headers, "notes", allow_provider=True)
    wait_state(client, headers, rid, "verifying")
    team.control(client, headers, rid, "accept").raise_for_status()
    before(room)
    client.post(
        "/operations/accept", headers=headers, json={"revision": 1, "note": NOTE}
    ).raise_for_status()
    return room, headers


def publish(client, headers, **choices):
    query = {k: v for k, v in choices.items() if k in ("names", "titles")}
    shown = client.get("/receipts/preview", headers=headers, params=query)
    seen = shown.raise_for_status().json()["digest"]
    made = client.post("/receipts", headers=headers, json={"seen": seen, **choices})
    return made.raise_for_status().json()


def check(tmp_path, content, key):
    """Run the verifier the way an outsider would: the file alone, outside the project."""
    path = tmp_path / "receipt.json"
    path.write_text(content)
    return subprocess.run(
        [sys.executable, receipts.VERIFIER, str(path), "--public-key", key],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )


def test_an_outsider_reads_and_verifies_a_receipt(client, monkeypatch, tmp_path):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
    page = client.get(made["path"]).raise_for_status()
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["Cache-Control"] == "no-store"
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert "noindex" in page.headers["X-Robots-Tag"]
    for part in ("Ada", "Owner", "notes", "Cost", "Signature", made["key"]):
        assert part in page.text
    document = client.get(made["path"] + ".json").raise_for_status()
    done = check(tmp_path, document.text, made["key"])
    assert done.returncode == 0, done.stderr
    assert "Signature is valid" in done.stdout
    statement = json.loads(document.json()["body"])
    assert statement["accepted"]["by"] == "Owner"
    assert statement["tasks"][0]["done_by"] == "Ada"
    assert statement["cost"]
    assert client.get("/receipt/verify.py").raise_for_status().text.startswith('"""')


def test_a_changed_receipt_does_not_verify(client, monkeypatch, tmp_path):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
    document = client.get(made["path"] + ".json").json()
    changed = {**document, "body": document["body"].replace("Ada", "Eve")}
    done = check(tmp_path, json.dumps(changed), made["key"])
    assert done.returncode != 0 and "does not fit" in done.stderr
    other = audit_chain.public(audit_chain.Ed25519PrivateKey.generate())
    done = check(tmp_path, json.dumps(document), other)
    assert done.returncode != 0 and "another key" in done.stderr
    done = check(tmp_path, json.dumps({**document, "key": other}), other)
    assert done.returncode != 0 and "does not fit" in done.stderr
    # A field outside the signed text could be read as part of the evidence.
    done = check(tmp_path, json.dumps({**document, "note": "x"}), made["key"])
    assert done.returncode != 0


def test_private_text_and_secrets_stay_out(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        room, headers = accepted(client, ws, monkeypatch)
        preview = client.get("/receipts/preview", headers=headers).json()
        assert "Fix the report" in preview["page"]
        made = publish(client, headers)
        bare = publish(client, headers, names=False, titles=False)
    for path in (made["path"], made["path"] + ".json"):
        text = client.get(path).text
        for private in (*HIDDEN, room["owner"], room["api_key"]):
            assert private not in text, private
        assert "Fix the report" in text
    for private in HIDDEN:
        assert private not in json.dumps(preview), private
    for path in (bare["path"], bare["path"] + ".json"):
        text = client.get(path).text
        for private in (*HIDDEN, "Fix the report", "Ada", "Owner", "notes"):
            assert private not in text, private
        assert "Agent 1" in text and "Person 1" in text and "Task 1" in text
    with server.store.connect() as db:
        stored = str(db.execute("select * from mission_receipts").fetchall())
    for made_one in (made, bare):
        assert made_one["path"].rsplit("/", 1)[1] not in stored


def test_names_left_out_are_left_out_of_titles_too(client, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "ADDRESS", "the desk of Ada")
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers, names=False)
    text = client.get(made["path"]).text
    assert "the desk of [name]" in text and "Ada" not in text


def test_only_what_was_previewed_is_published(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        seen = client.get("/receipts/preview", headers=headers).json()["digest"]
        body = {"seen": seen, "names": False}
        assert client.post("/receipts", headers=headers, json=body).status_code == 409
        for days in (0, 366):
            body = {"seen": seen, "days": days}
            answer = client.post("/receipts", headers=headers, json=body)
            assert answer.status_code == 422


def test_a_link_expires_and_can_be_revoked(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        first, second = publish(client, headers), publish(client, headers, days=1)
        gone = client.get("/receipt/" + "a" * 43)
        assert gone.status_code == 404
        client.post(
            f"/receipts/{first['id']}/revoke", headers=headers
        ).raise_for_status()
        with server.store.connect() as db:
            db.execute(
                """update mission_receipts set expires=now()-interval '1 second'
                where id=%s""",
                (second["id"],),
            )
        listed = client.get("/receipts", headers=headers).json()
    assert {one["id"]: one["state"] for one in listed} == {
        first["id"]: "revoked",
        second["id"]: "expired",
    }
    for made in (first, second):
        for path in (made["path"], made["path"] + ".json"):
            answer = client.get(path)
            # The same answer as for a link that never was.
            assert (answer.status_code, answer.text) == (404, gone.text)


def test_who_may_publish(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        room = create(client)
        headers = team.owner(ws, room)
        team.mission(client, headers)
        assert client.get("/receipts/preview", headers=headers).status_code == 409
    with client.websocket_connect("/stream") as ws:
        room, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
        with client.websocket_connect("/stream") as other:
            stranger = team.owner(other, create(client))
            answer = client.post(f"/receipts/{made['id']}/revoke", headers=stranger)
            assert answer.status_code == 404
            assert client.get("/receipts", headers=stranger).json() == []
        member = client.post(
            "/keys",
            headers={**headers, "X-Owner": room["owner"]},
            json={"name": "Guest", "human": True, "role": "observer"},
        ).raise_for_status()
        with client.websocket_connect("/stream") as second:
            guest = key_join(second, room, "Guest", member.json()["api_key"], True)[0]
            assert client.get("/receipts/preview", headers=guest).status_code == 403
            assert client.get("/receipts", headers=guest).status_code == 403
    assert client.get(made["path"]).status_code == 200


def test_a_withdrawn_acceptance_is_said_on_the_page(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
        assert "withdrawn" not in client.get(made["path"]).text
        with server.store.connect() as db:
            db.execute("update primary_missions set accepted_revision=null")
    assert "withdrawn" in client.get(made["path"]).text


def test_a_server_without_a_signing_key_publishes_nothing(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        monkeypatch.setattr(audit_chain, "private_key", lambda create=False: None)
        answer = client.get("/receipts/preview", headers=headers)
    assert answer.status_code == 503 and "MESH_AUDIT_KEY" in answer.text


@pytest.mark.parametrize("path", ["/receipt/{}", "/receipt/{}.json"])
def test_the_request_log_does_not_keep_the_link(path, caplog):
    token = "T" * 43
    with caplog.at_level(logging.INFO, "uvicorn.access"):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "a", "GET", path.format(token), "1.1", 200
        )
    assert token not in caplog.text and "/receipt/" in caplog.text


def test_a_receipt_lists_what_was_accepted_and_what_it_rests_on(client, monkeypatch):
    """Files of another try are no part of the accepted work, and what a result was made
    from is not what it produced."""
    versions = {"open": 2, "closed": 1, "draft": 1}

    def handed_in(_):
        with server.store.connect() as db:
            room = db.execute("select room from agent_runs").fetchone()[0]
            for fid, name in (
                ("open", "facts.md"),
                ("closed", "salaries.md"),
                ("draft", "rejected.md"),
            ):
                db.execute(
                    "insert into files(room,id,name,restricted) values(%s,%s,%s,%s)",
                    (room, fid, name, fid == "closed"),
                )
                for version in (1, 2):
                    db.execute(
                        """insert into versions(room,id,version,author,content)
                        values(%s,%s,%s,'Owner',%s)""",
                        (room, fid, version, f"{fid}{version}".encode()),
                    )
            eid = uuid.uuid4()
            db.execute(
                """insert into knowledge_entries(room,id,owner,visibility)
                values(%s,%s,'Owner','sandbox')""",
                (room, eid),
            )
            db.execute(
                """insert into knowledge_versions(room,entry,version,title,content,kind,
                language) values(%s,%s,1,%s,'PRIVATE-FINDING','fact','en')""",
                (room, eid, f"Prices from {EMAIL}"),
            )
            given = {
                "artifacts": [
                    {"file": fid, "version": versions[fid], "name": fid, "sha256": "x"}
                    for fid in ("open", "closed")
                ],
                "evidence": [{"id": str(eid), "version": 1}],
            }
            db.execute(
                """update agent_runs set checkpoint=jsonb_set(checkpoint,'{submission}',
                (checkpoint->'submission')||%s::jsonb)""",
                (json.dumps(given),),
            )

    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch, handed_in)
        made = publish(client, headers)
        bare = publish(client, headers, titles=False)
    task = json.loads(client.get(made["path"] + ".json").json()["body"])["tasks"][0]
    sha = hashlib.sha256(b"open2").hexdigest()
    assert task["files"] == [{"name": "facts.md", "version": 2, "sha256": sha}]
    assert task["left_out"] == 1
    assert [source["name"] for source in task["sources"]] == ["Prices from [redacted]"]
    text = client.get(made["path"]).text
    for private in ("salaries", "rejected", "PRIVATE-FINDING", EMAIL):
        assert private not in text
    text = client.get(bare["path"]).text
    assert "facts.md" not in text and "Prices" not in text and "Finding 1" in text


@pytest.mark.parametrize(
    ("text", "private"),
    [
        ("gcc -I/home/carol/inc/x a.c", "carol"),
        ("read /home/carol/My\\ Project/plan.md", "Project"),
        ("ssh fe80::1ff:fe23:4567:890a", "890a"),
        ("open localhost:8080/admin", "8080"),
        ("psql db.prod.example.com:5432", "example"),
        ("see www.customer.com/x", "customer"),
        ("curl --password hunter2 x", "hunter2"),
        ("curl -u carol:hunter22 x", "hunter22"),
        ("deploy --token=abcdef123456", "abcdef"),
        ("API_TOKEN=abc deploy", "abc"),
        ("\\\\fileserver\\share\\x", "fileserver"),
    ],
)
def test_private_forms_are_removed(text, private):
    assert private not in receipts.clean(text)


@pytest.mark.parametrize(
    "text",
    [
        "python -m pytest -q tests/unit/a.py",
        "Fix the token count at 12:30:45 and/or/else",
    ],
)
def test_plain_text_stays(text):
    assert receipts.clean(text) == text


def test_a_long_text_is_shortened_before_it_is_cleaned():
    started = time.perf_counter()
    assert len(receipts.clean("a-" * 4000)) == receipts.SHORT
    assert time.perf_counter() - started < 0.5
    # A cut through a private word must not leave a part of it that nobody recognises.
    text = f"{'/home/carol/x' * 75} {'mail ' * 3}carol.longname@example.com"
    assert "carol" not in receipts.clean(text)


def test_publishing_and_revoking_are_in_the_audit_trail(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
        for _ in range(2):
            client.post(
                f"/receipts/{made['id']}/revoke", headers=headers
            ).raise_for_status()
        for kind in ("mission.receipt.published", "mission.receipt.revoked"):
            (event,) = team.events(client, headers, kind)
            assert event["actor"] == "Owner"
            assert event["payload"]["receipt"] == made["id"]
            assert made["path"].rsplit("/", 1)[1] not in json.dumps(event)


def test_the_checker_shows_the_signed_content_and_needs_the_right_key(
    client, monkeypatch, tmp_path
):
    """The page comes from the server, so the reader needs the facts from the file."""
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        made = publish(client, headers)
    page = client.get(made["path"]).text
    # Whoever doubts the server must not take the checker from it.
    assert "github.com/SalahHassani/costramesh" in page
    document = client.get(made["path"] + ".json").json()
    done = check(tmp_path, json.dumps(document), made["key"])
    assert '"done_by": "Ada"' in done.stdout
    other = audit_chain.public(audit_chain.Ed25519PrivateKey.generate())
    done = check(tmp_path, json.dumps({**document, "key": other}), made["key"])
    assert done.returncode != 0


def test_the_simulated_first_mission_gives_a_receipt_with_its_tests(client):
    with client.websocket_connect("/stream") as ws:
        headers = team.owner(ws, create(client))
        step = client.post("/example/start", headers=headers).json()["next"]
        while step:
            path = (
                f"/plan/tasks/{step['task']}/accept"
                if step["action"] == "accept_task"
                else "/operations/accept"
            )
            client.post(path, headers=headers, json={"revision": step["revision"]})
            step = client.get("/example", headers=headers).json()["next"]
        made = publish(client, headers)
        bare = publish(client, headers, names=False)
    statement = json.loads(client.get(made["path"] + ".json").json()["body"])
    states = [c["state"] for task in statement["tasks"] for c in task["checks"]]
    assert states and len(statement["tasks"]) == 2
    assert any("simulation" in line for line in statement["limitations"])
    # Nobody may read that a person did what a program did.
    assert {task["done_by"] for task in statement["tasks"]} == {"system:example"}
    assert "Done by system:example." in client.get(bare["path"]).text
