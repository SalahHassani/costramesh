"""Tasks in the owner's Git repository: a branch each, and only commits leave (M99)."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import test_external_worker

import server
from bridges.repository import Pulls, Repository, clean, shown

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
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.path, self.headers["Authorization"], body))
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


def test_an_accepted_task_becomes_one_draft_pull_request(desk, origin, github):
    api, asked = github
    rid = desk.ask("edit", "EDIT app.py")
    worker = publishing(desk, origin, api)
    publish(worker)
    assert not asked and git(origin, "branch", "--format=%(refname:short)") == "main"
    decide(desk, rid, "accept")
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
    decide(desk, rid, "accept")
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
    decide(desk, rid, "accept")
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
    decide(desk, rid, "accept")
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
    publish(worker)
    assert not asked and desk.run(rid)["changes"]["pull_url"] is None
