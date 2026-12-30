"""Tasks in the owner's Git repository: a branch each, and only commits leave (M99)."""

import subprocess

import pytest
import test_external_worker

from bridges.repository import Repository, shown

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
    assert submitted["commits"][0]["subject"].startswith("edit: ")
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
