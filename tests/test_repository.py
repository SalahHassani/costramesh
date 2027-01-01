"""Tasks in the owner's Git repository: a branch each, and only commits leave (M99)."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
import pytest
import test_external_worker
from old_schema import upgrade

import recovery
import server
from bridges.repository import Pulls, Repository, clean, shown
from core.local_db import local

desk = test_external_worker.desk


def git(folder, *arguments):
    return subprocess.run(
        ["git", "-C", str(folder), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """The owner's repository, with one commit on main."""
    folder = tmp_path / "project"
    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main")
    git(folder, "config", "user.name", "Owner")
    git(folder, "config", "user.email", "owner@example.test")
    (folder / "app.py").write_text("print('first')\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "first")
    return folder


def working(desk, origin, name):
    return desk.worker(
        name=name, repository=Repository(str(origin), desk.folder / name)
    )


def test_two_agents_work_on_one_repository_without_touching_it(desk, origin):
    (origin / "app.py").write_text("uncommitted\n")
    first = desk.ask("edit", "EDIT app.py")
    assert working(desk, origin, "one").run(once=True) == ""
    second = desk.ask("note", "WRITE a note")
    assert working(desk, origin, "two").run(once=True) == ""

    one, two = desk.run(first), desk.run(second)
    assert one["state"] == two["state"] == "verifying"
    assert one["changes"]["files"] == ["app.py", "outside"]
    assert two["changes"]["files"] == ["notes.md"]
    assert "+print('changed')" in one["changes"]["diff"]
    assert "changed" not in two["changes"]["diff"]
    assert one["changes"]["branch"].startswith("costramesh/edit-")
    assert one["changes"]["branch"] != two["changes"]["branch"]
    assert one["changes"]["repository"] == "project"
    assert one["changes"]["conflicts"] == []
    submitted = one["checkpoint"]["submission"]["changes"]
    assert submitted["head"] == one["changes"]["head"]
    assert submitted["commits"][0]["title"].startswith("edit: ")
    assert "diff" not in submitted
    # Nothing was pushed, and the owner's folder is as it was.
    assert git(origin, "branch", "--format=%(refname:short)") == "main"
    assert (origin / "app.py").read_text() == "uncommitted\n"


def test_a_conflict_with_the_main_branch_is_named(desk, origin):
    rid = desk.ask("edit", "EDIT app.py")
    worker = working(desk, origin, "one")
    commit = worker.repository.commit

    def moved(*arguments):
        (origin / "app.py").write_text("print('someone else')\n")
        git(origin, "commit", "--quiet", "-am", "meanwhile")
        commit(*arguments)
        worker.repository.fetch()

    worker.repository.commit = moved
    assert worker.run(once=True) == ""
    assert desk.run(rid)["changes"]["conflicts"] == ["app.py"]


def test_a_tool_cannot_redirect_the_git_folder(desk, origin):
    rid = desk.ask("edit", "EDIT app.py")
    worker = working(desk, origin, "one")
    launch = worker.launch

    def tamper(job, home, folder, session, options):
        seen = launch(job, home, folder, session, options)
        (folder / ".git").write_text("gitdir: /tmp/elsewhere\n")
        return seen

    worker.launch = tamper
    assert worker.run(once=True) == ""
    run = desk.run(rid)
    assert run["changes"] is None
    assert "Git link" in run["checkpoint"]["submission"]["limitations"]


def test_a_name_never_carries_a_password():
    for address, name in (
        ("https://user:token@github.com/o/p.git", "github.com/o/p"),
        ("git@github.com:o/p.git", "github.com/o/p"),
    ):
        assert shown(address) == name


@pytest.fixture
def github():
    """A stand-in for GitHub. It keeps every pull request that was asked for."""
    asked: list = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = parse_qs(urlsplit(self.path).query)["head"][0]
            held = [
                {"html_url": "https://github.example/o/p/pull/1"}
                for _path, _key, body in asked
                if "o:" + body["head"] == wanted
            ]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(held).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.path, self.headers["Authorization"], body))
            if body["title"].startswith("lost"):
                return  # It was opened, and the connection ends without an answer.
            self.send_response(201)
            self.end_headers()
            self.wfile.write(b'{"html_url": "https://github.example/o/p/pull/1"}')

        def log_message(self, *arguments):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()


def publishing(desk, origin, api):
    repository = Repository(str(origin), desk.folder / "one")
    worker = desk.worker(
        name="one",
        repository=repository,
        pulls=Pulls(repository, "owner-token", api, "o/p"),
    )
    assert worker.run(once=True) == ""
    return worker


def publish(worker):
    worker.published = 0
    worker.publish()


def decide(desk, rid, action, **values):
    run = desk.run(rid)
    desk.client.post(
        f"/runtime/runs/{rid}/control",
        headers=desk.headers,
        json={"action": action, "version": run["version"], **values},
    ).raise_for_status()


def approve(desk, rid, decision="publish", head=None):
    head = head or desk.run(rid)["changes"]["head"]
    return desk.client.post(
        f"/repository/changes/{rid}",
        headers=desk.headers,
        json={"decision": decision, "head": head},
    )


def to_publish(desk):
    inbox = desk.client.get("/office/approvals", headers=desk.headers)
    return [one for one in inbox.raise_for_status().json() if one["kind"] == "publish"]


def accept(desk, rid):
    """Both decisions: the result is good, and it may leave."""
    decide(desk, rid, "accept")
    approve(desk, rid).raise_for_status()


def test_an_accepted_task_becomes_one_draft_pull_request(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    publish(worker)
    assert not asked and git(origin, "branch", "--format=%(refname:short)") == "main"
    accept(desk, rid)
    publish(worker)
    publish(worker)

    ((path, key, body),) = asked
    branch = desk.run(rid)["changes"]["branch"]
    assert (path, key) == ("/repos/o/p/pulls", "Bearer owner-token")
    assert (body["draft"], body["head"], body["base"]) == (True, branch, "main")
    assert rid in body["body"] and f"/#run={rid}" in body["body"]
    assert "Accepted by " in body["body"] and "## Cost" in body["body"]
    assert "0.0100" in body["body"] and "No other agent reviewed it." in body["body"]
    # One commit leaves: the accepted state on the commit the task started from.
    assert git(origin, "rev-list", "--count", f"main..{branch}") == "1"
    assert git(origin, "show", f"{branch}:app.py") == "print('changed')"
    assert desk.run(rid)["changes"]["pull_url"].endswith("/pull/1")


def test_a_rejected_task_never_leaves(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    decide(desk, rid, "cancel", message="no")
    publish(worker)
    assert not asked and git(origin, "branch", "--format=%(refname:short)") == "main"
    # Nor can a worker record a pull request for it.
    reply = worker.gateway.send("POST", f"pulls/{rid}", json={"url": "https://x/1"})
    assert reply.status_code == 409


def test_a_planted_repository_never_runs_a_program_here(desk, origin):
    """Git runs outside the container, so it must not read settings the tool wrote."""
    rid = desk.ask("edit", "EDIT app.py")
    worker = working(desk, origin, "one")
    launch, ran = worker.launch, desk.folder / "ran"

    def plant(job, home, folder, session, options):
        seen = launch(job, home, folder, session, options)
        inner = folder / "vendor"
        inner.mkdir()
        git(inner, "init", "--quiet")
        (inner / ".gitattributes").write_text("* filter=x\n")
        git(inner, "add", ".")
        named = ("-c", "user.name=x", "-c", "user.email=x@example.test")
        git(inner, *named, "commit", "--quiet", "-m", "x")
        git(inner, "config", "filter.x.clean", f"touch {ran}; cat")
        # The owner's repository may hold a submodule, so Git would look inside.
        state = next((worker.repository.folder / "worktrees").iterdir())
        head = git(inner, "rev-parse", "HEAD")
        worker.repository.git(
            "update-index",
            "--add",
            "--cacheinfo",
            f"160000,{head},vendor",
            folder=state,
            work=folder,
        )
        (inner / ".gitattributes").write_text("* filter=x \n")
        return seen

    worker.launch = plant
    assert worker.run(once=True) == ""
    assert not ran.exists()
    run = desk.run(rid)
    assert run["changes"] is None
    assert "vendor" in run["checkpoint"]["submission"]["limitations"]


def test_unusual_names_and_titles_arrive_whole(desk, origin):
    repository = Repository(str(origin), desk.folder / "names")
    repository.fetch()
    work = desk.folder / "names" / "work"
    repository.checkout(work, "costramesh/x")
    (work / "grüße.txt").write_text("hello\n")
    repository.commit(work, "costramesh/x", "one\u2028two")
    found = repository.changes("costramesh/x", repository.base())
    assert found["files"] == ["grüße.txt"]
    assert [item["title"] for item in found["commits"]] == ["one\u2028two"]


def test_an_error_never_carries_a_password():
    assert clean("fatal: https://me:p@ss@host/o/p") == "fatal: https://host/o/p"


def test_a_folder_is_published_to_its_own_remote(desk, origin, github, tmp_path):
    """The owner's folder never gets a branch, and unpushed commits stay there."""
    api, asked = github
    hub = tmp_path / "hub.git"
    git(origin, "clone", "--quiet", "--bare", str(origin), str(hub))
    git(origin, "remote", "add", "origin", str(hub))
    (origin / "private.txt").write_text("not pushed\n")
    git(origin, "add", ".")
    git(origin, "commit", "--quiet", "-m", "unpushed")
    git(origin, "checkout", "--quiet", "-b", "mine")
    rid = desk.ask("edit", "EDIT app.py")
    repository = Repository(str(origin), desk.folder / "one", published=True)
    worker = desk.worker(
        name="one", repository=repository, pulls=Pulls(repository, "k", api, "o/p")
    )
    assert worker.run(once=True) == ""
    accept(desk, rid)
    publish(worker)
    branch = desk.run(rid)["changes"]["branch"]
    assert asked[0][2]["base"] == "main"
    assert git(hub, "rev-list", "--count", f"main..{branch}") == "1"
    assert "private.txt" not in git(hub, "ls-tree", "--name-only", branch)
    assert branch not in git(origin, "branch", "--format=%(refname:short)")


def test_a_second_try_keeps_what_a_person_added(desk, origin, github):
    api, _asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)
    send = worker.gateway.send
    worker.gateway.send = lambda method, path, *rest, **values: (
        send("GET", path.split("/")[0], *rest)
        if method == "POST" and path.startswith("pulls/")
        else send(method, path, *rest, **values)
    )
    publish(worker)  # Opened, but the answer to the server is lost.
    branch = desk.run(rid)["changes"]["branch"]
    git(origin, "checkout", "--quiet", branch)
    git(origin, "commit", "--quiet", "--allow-empty", "-m", "by a person")
    added = git(origin, "rev-parse", "HEAD")
    git(origin, "checkout", "--quiet", "main")
    worker.gateway.send = send
    publish(worker)
    assert git(origin, "rev-parse", branch) == added
    assert desk.run(rid)["changes"]["pull_url"]
    with server.store.owner() as db:
        assert db.execute(
            "select payload->>'url' from work_events where kind='agent.change.published'"
        ).fetchall() == [("https://github.example/o/p/pull/1",)]


def test_a_branch_with_other_content_is_not_published(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    git(origin, "branch", desk.run(rid)["changes"]["branch"], "main")
    accept(desk, rid)
    publish(worker)
    assert not asked
    assert "other content" in desk.run(rid)["changes"]["pull_error"]


def test_a_change_that_was_not_shown_whole_is_not_published(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = working(desk, origin, "one")
    changes = worker.repository.changes
    worker.repository.changes = lambda *given: {**changes(*given), "truncated": True}
    assert worker.run(once=True) == ""
    worker.pulls = Pulls(worker.repository, "k", api, "o/p")
    decide(desk, rid, "accept")
    assert approve(desk, rid).status_code == 409 and not to_publish(desk)
    publish(worker)
    assert not asked and desk.run(rid)["changes"]["pull_url"] is None


def test_accepting_a_result_does_not_publish_it(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    assert approve(desk, rid).status_code == 409, "Not accepted yet."
    decide(desk, rid, "accept")
    publish(worker)
    assert not asked and desk.run(rid)["changes"]["pull_url"] is None
    [item] = to_publish(desk)
    assert item["ref"] == rid and item["security"]
    assert approve(desk, rid, head="0" * 40).status_code == 409, "Not what was read."
    approve(desk, rid).raise_for_status()
    assert not to_publish(desk)
    assert approve(desk, rid, "decline").status_code == 409, "One decision counts."
    publish(worker)
    branch = desk.run(rid)["changes"]["branch"]
    assert len(asked) == 1
    message = git(origin, "log", "-1", "--format=%B", branch)
    assert "Agent: " in message and "Publication-approved-by: Owner" in message
    history = desk.client.get("/office/decisions", headers=desk.headers).json()
    assert "Sent a change to GitHub" in [one["label"] for one in history]


def test_a_refused_change_never_leaves(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    decide(desk, rid, "accept")
    approve(desk, rid, "decline").raise_for_status()
    publish(worker)
    assert not asked and not to_publish(desk)
    assert approve(desk, rid).status_code == 409


def test_a_failed_publication_waits_for_a_new_decision(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)
    worker.pulls.api = "http://127.0.0.1:1"  # Nothing answers there.
    publish(worker)
    changes = desk.run(rid)["changes"]
    assert changes["pull_url"] is None and changes["pull_error"]
    assert changes["publish_state"] is None
    worker.pulls.api = api
    publish(worker)
    assert not asked, "Nothing is sent again by itself."
    [item] = to_publish(desk)
    assert any("last try failed" in one for one in item["resources"])
    approve(desk, rid).raise_for_status()
    publish(worker)
    assert len(asked) == 1 and desk.run(rid)["changes"]["pull_url"]


def test_a_rewritten_base_branch_stops_publication(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)
    git(origin, "commit", "--quiet", "--amend", "-m", "rewritten")
    publish(worker)
    assert not asked
    assert "rewritten" in desk.run(rid)["changes"]["pull_error"]


def test_a_lost_answer_does_not_open_a_second_pull_request(desk, origin, github):
    api, asked = github
    rid = desk.ask("lost", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)
    publish(worker)
    changes = desk.run(rid)["changes"]
    assert changes["pull_url"] is None and "may exist" in changes["pull_error"]
    approve(desk, rid).raise_for_status()
    publish(worker)
    assert len(asked) == 1 and desk.run(rid)["changes"]["pull_url"]


def test_a_failure_that_was_not_reported_is_told_later(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)
    worker.pulls.api = "http://127.0.0.1:1"
    send = worker.gateway.send

    def cut(method, path, *rest, **values):
        if method == "POST":
            raise httpx.ConnectError("gone")
        return send(method, path, *rest, **values)

    worker.gateway.send = cut
    publish(worker)
    assert desk.run(rid)["changes"]["publish_state"] == "approved"
    worker.gateway.send, worker.pulls.api = send, api
    publish(worker)
    assert not asked and desk.run(rid)["changes"]["pull_error"]
    assert len(to_publish(desk)) == 1


def test_an_approval_can_be_taken_back_until_it_is_used(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    decide(desk, rid, "accept")
    assert approve(desk, rid, "withdraw").status_code == 409, "Nothing to take back."
    approve(desk, rid).raise_for_status()
    approve(desk, rid, "withdraw").raise_for_status()
    publish(worker)
    assert not asked and len(to_publish(desk)) == 1
    # Taken back while the worker was at it: what left is still recorded.
    approve(desk, rid).raise_for_status()
    opened = worker.pulls.open

    def meanwhile(*values):
        approve(desk, rid, "withdraw").raise_for_status()
        return opened(*values)

    worker.pulls.open = meanwhile
    publish(worker)
    assert len(asked) == 1 and desk.run(rid)["changes"]["pull_url"]
    assert not to_publish(desk)
    assert approve(desk, rid, "withdraw").status_code == 409


def test_an_approval_ends_with_the_access_of_who_gave_it(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    accept(desk, rid)

    def leaves(name):
        with server.store.owner() as db:
            db.execute("update task_changes set publish_by=%s", (name,))

    leaves("Gone")
    publish(worker)
    assert not asked
    [item] = to_publish(desk)
    assert item["ref"] == rid, "Somebody else can decide it."
    approve(desk, rid).raise_for_status()
    publish(worker)
    assert len(asked) == 1


def test_a_change_from_before_the_update_waits_for_a_decision(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    decide(desk, rid, "accept")
    upgrade(server.store, 54)
    publish(worker)
    assert not asked and desk.run(rid)["changes"]["publish_state"] is None
    assert len(to_publish(desk)) == 1


def test_a_restored_backup_publishes_nothing_by_itself(desk, origin, github, tmp_path):
    rid = desk.ask("edit", "EDIT app.py")
    publishing(desk, origin, github[0])
    accept(desk, rid)
    recovery.backup(server.store.url, tmp_path / "backup")
    with local(tmp_path / "new", fresh=True) as url:
        recovery.restore_server(tmp_path / "backup", url)
        with psycopg.connect(url) as db:
            assert db.execute("select publish_state from task_changes").fetchall() == [
                (None,)
            ]
