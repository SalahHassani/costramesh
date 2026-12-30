"""M105: a signed receipt of an accepted mission that an outsider can read and check."""

import json
import logging
import subprocess
import sys

import office_team as team
import pytest
from test_agent_runtime import wait_state
from test_membership import create, key_join

import audit_chain
import receipts
import server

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


def accepted(client, ws, monkeypatch):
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


def test_sources_are_named_and_restricted_files_are_not(client, monkeypatch):
    with client.websocket_connect("/stream") as ws:
        _, headers = accepted(client, ws, monkeypatch)
        with server.store.connect() as db:
            room = db.execute("select room from mission_acceptances").fetchone()[0]
            for fid, name, restricted in (
                ("open", "facts.md", False),
                ("closed", "salaries.md", True),
            ):
                db.execute(
                    "insert into files(room,id,name,restricted) values(%s,%s,%s,%s)",
                    (room, fid, name, restricted),
                )
        used = [
            {"file": fid, "name": name, "version": 1, "sha256": fid * 2}
            for fid, name in (("open", "facts.md"), ("closed", "salaries.md"))
        ]
        monkeypatch.setattr(
            receipts.footprint,
            "produced",
            lambda db, room, task: {"files": used, "code": []},
        )
        made = publish(client, headers)
    text = client.get(made["path"]).text
    assert "facts.md" in text and "openopen" in text
    assert "salaries.md" not in text and "closedclosed" not in text
    assert "Restricted: 1 not shown." in text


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
    statement = json.loads(client.get(made["path"] + ".json").json()["body"])
    states = [c["state"] for task in statement["tasks"] for c in task["checks"]]
    assert states and len(statement["tasks"]) == 2
    assert any("simulation" in line for line in statement["limitations"])
