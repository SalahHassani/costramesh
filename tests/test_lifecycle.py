"""What is removed, what is kept, and what a backup must contain."""

import gzip
import json

import pytest
from fastapi.testclient import TestClient
from gateway_worker import connect
from office_team import mission, owner, start, task
from test_membership import create

import lifecycle
import recovery
import schema
import server


def rows(query, *values):
    with server.store.connect() as db:
        return db.execute(query, values).fetchall()


def test_every_table_has_a_class(client):
    with server.store.connect() as db:
        assert set(lifecycle.sizes(db)) == set(lifecycle.KIND)
    names = " ".join(lifecycle.CLASSES.values()).split()
    assert len(names) == len(set(names))
    protected = {lifecycle.AUDIT, lifecycle.DELIVERABLE, lifecycle.ACTIVE}
    removable = {*lifecycle.REMOVED, *lifecycle.PURGED}
    assert not {name for name in removable if lifecycle.KIND[name] in protected}


@pytest.fixture
def desk(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers)
        aid, worker = connect(client, headers, "Builder")
        task(client, headers, "notes", aid)
        yield client, headers, aid, worker


def test_old_request_keys_go_without_a_worker_connecting(desk, monkeypatch):
    _, _, aid, _ = desk
    monkeypatch.setattr(lifecycle, "BATCH", 2)
    with server.store.connect() as db:
        db.execute(
            """insert into gateway_requests(room,agent,key,digest,response,created)
            select room,id,'old-key-'||n,'','{}',now()-interval '2 days'
            from agents,generate_series(1,5) n where id=%s""",
            (aid,),
        )
        db.execute(
            """insert into gateway_requests(room,agent,key,digest,response)
            select room,id,'new-key','','{}' from agents where id=%s""",
            (aid,),
        )
    result = lifecycle.tidy(server.store.connect)
    assert result["removed"]["gateway_requests"] == 5 and not result["archived"]
    assert rows("select key from gateway_requests") == [("new-key",)]
    # A daily sample makes growth visible.
    with server.store.connect() as db:
        db.execute("update storage_samples set day=day-7,bytes=0")
        found = {item["table"]: item for item in lifecycle.report(db)}
    assert found["rooms"]["growth"] == found["rooms"]["bytes"] > 0
    assert {item["class"] for item in found.values()} <= set(lifecycle.CLASSES)


def test_only_one_process_cleans(client):
    with server.store.connect() as other:
        other.execute("select pg_advisory_lock(%s)", (lifecycle.LOCK,))
        assert lifecycle.tidy(server.store.connect)["removed"] == {}
    assert lifecycle.tidy(server.store.connect)["removed"]


def history(client, headers, aid):
    """A project with a first draft, a later draft and the version a person approved."""
    rid = start(client, headers, "notes", allow_provider=True)
    with server.store.connect() as db:
        room = db.execute("select id from rooms").fetchone()[0]
        db.execute(
            "update agent_runs set state='completed' where room=%s and id=%s",
            (room, rid),
        )
        db.execute("update work_tasks set status='completed'")
        db.execute(
            """insert into tool_executions(room,id,run,step,task,agent,agent_revision,
            mission_revision,tool,version,input,input_digest,side_effect,state,output)
            values(%s,gen_random_uuid(),%s,1,'notes',%s,1,1,'t','1','{"q":"x"}','',false,
            'completed','{"a":"tool output"}')""",
            (room, rid, aid),
        )
        for sha in ("base", "draft", "final"):
            db.execute(
                "insert into code_blobs values(%s,%s,%s)", (room, sha, sha.encode())
            )
        db.execute(
            """with p as (insert into projects(room,id,name,owner,version)
              values(%(r)s,gen_random_uuid(),'App','Alex',2) returning id),
            v as (insert into project_versions(room,project,version,tree,digest,actor)
              select %(r)s,p.id,n,jsonb_build_object('app.py',t),'','Alex'
              from p,(values(1,'base'),(2,'final')) x(n,t) returning version),
            w as (insert into workspaces(room,id,project,base,task,agent,actor,profile,head,state)
              select %(r)s,gen_random_uuid(),p.id,1,'notes',%(a)s,'Alex','python',2,'approved'
              from p returning id)
            insert into workspace_revisions(room,workspace,number,tree,digest,author,message)
            select %(r)s,w.id,n,jsonb_build_object('app.py',t),'','a',''
            from w,(values(0,'base'),(1,'draft'),(2,'final')) x(n,t)""",
            {"r": room, "a": aid},
        )
    return room


def accept(client, headers):
    client.post(
        "/operations/accept", headers=headers, json={"revision": 1}
    ).raise_for_status()


def test_history_goes_only_from_old_accepted_missions(desk, monkeypatch, tmp_path):
    client, headers, aid, _ = desk
    room = history(client, headers, aid)
    count = "select (select count(*) from tool_executions),(select count(*) from workspace_revisions)"
    monkeypatch.setenv("MESH_ARCHIVE_DIR", str(tmp_path / "archive"))

    def round_():
        return lifecycle.tidy(server.store.connect)["archived"]

    def age():
        with server.store.connect() as db:
            db.execute("update work_events set created=now()-interval '40 days'")

    age()
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "30")
    assert round_() == []  # Nobody has accepted the mission.
    accept(client, headers)
    assert round_() == []  # It was accepted just now.
    age()
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "0")
    assert round_() == [] and rows(count) == [(1, 3)]
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "30")
    before = rows("select count(*) from work_events")[0][0]
    (done,) = round_()
    assert done["rows"] == {
        "workspace_checks": 0,
        "workspace_revisions": 2,
        "tool_executions": 1,
    }
    assert rows(count) == [(0, 1)]
    # The accepted code, its earlier version and every audit record are still there.
    assert rows("select sha from code_blobs order by sha") == [("base",), ("final",)]
    assert rows("select count(*) from project_versions") == [(2,)]
    assert rows("select count(*) from work_events") == [(before + 1,)]
    assert ("history.archived",) in rows("select action from audit where room=%s", room)
    with gzip.open(done["file"], "rt") as source:
        kept = [json.loads(line) for line in source]
    assert {item["table"] for item in kept} == {
        "workspace_revisions",
        "tool_executions",
    }
    assert "tool output" in json.dumps(kept)
    age()
    assert round_() == []


def test_failed_archive_removes_nothing(desk, monkeypatch, tmp_path):
    client, headers, aid, _ = desk
    history(client, headers, aid)
    accept(client, headers)
    with server.store.connect() as db:
        db.execute("update work_events set created=now()-interval '40 days'")
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "30")
    monkeypatch.setenv("MESH_ARCHIVE_DIR", str(blocked))
    assert lifecycle.Schedule().run(server.store.connect) is None
    assert rows("select count(*) from tool_executions") == [(1,)]


def test_history_needs_a_place_for_its_archive(monkeypatch):
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "30")
    monkeypatch.delenv("MESH_ARCHIVE_DIR", raising=False)
    with pytest.raises(ValueError):
        lifecycle.settings()
    monkeypatch.setenv("MESH_KEEP_HISTORY_DAYS", "-1")
    with pytest.raises(ValueError):
        lifecycle.settings()


def test_backup_compares_every_table_and_stops_checks(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PG_LOCAL_DIR", str(tmp_path / "postgres"))
    with TestClient(server.app) as client, client.websocket_connect("/stream") as ws:
        headers = owner(ws, create(client))
        mission(client, headers)
        aid, _ = connect(client, headers, "Builder")
        task(client, headers, "notes", aid)
        history(client, headers, aid)
        with server.store.connect() as db:
            db.execute(
                """insert into workspace_checks(room,id,workspace,number,digest,profile,actor,
                actor_digest,state) select room,gen_random_uuid(),id,2,'','python','Alex','','running'
                from workspaces"""
            )
        found = recovery.backup(server.store.url, tmp_path / "archive")
        assert set(found["all"]["tables"]) == set(lifecycle.KIND)
        assert found["all"]["tables"]["audit"]["rows"] > 0
        assert found["all"]["counters"]["work_events_cursor_seq"] > 0
    recovery.restore(tmp_path / "archive", tmp_path / "restored")
    with recovery.local(tmp_path / "restored") as url:
        import psycopg

        with psycopg.connect(url) as db:
            assert db.execute("select state from workspace_checks").fetchall() == [
                ("cancelled",)
            ]
    # An older archive names its own tables and is still accepted.
    manifest = tmp_path / "archive" / "manifest.json"
    data = json.loads(manifest.read_text())
    with recovery.local(tmp_path / "postgres") as url, psycopg.connect(url) as db:
        older = recovery.workspace_inventory(db, ("rooms", "agents", "projects"))
    changed = data["inventory"].pop("all")
    data |= {"format": 2, "inventory": {**data["inventory"], "workspace": older}}
    manifest.write_text(json.dumps(data))
    assert recovery.verify(tmp_path / "archive")["verified"]["workspace"] == older
    # A difference in a table that nothing compared before is noticed.
    changed["tables"]["audit"]["rows"] += 1
    data["inventory"].pop("workspace")
    data |= {"format": 3, "inventory": {**data["inventory"], "all": changed}}
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="differs"):
        recovery.verify(tmp_path / "archive")


def test_upgrade_adds_the_samples(client):
    with server.store.connect() as db:
        db.execute(
            "drop table storage_samples,usage_records,provider_statements,usage_limits; drop index gateway_request_age; alter table run_artifacts drop column attempt"
        )
        db.execute("update mesh_schema set revision=23")
    server.store.setup(server.store.url)
    assert rows("select revision from mesh_schema") == [(schema.VERSION,)]
    assert rows("select count(*) from storage_samples") == [(0,)]
