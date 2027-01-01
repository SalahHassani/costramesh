"""M129: work in a folder of the owner, and save to it only on a person's word."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
import test_external_worker
from test_repository import decide, git, publish, to_publish, working

from bridges.repository import GitError, Repository
from join import own_folder

desk = test_external_worker.desk


def change(repository, folder, branch, files, links=()):
    """A run's commit on its own branch, and what the server would ask to save."""
    work = folder / branch.replace("/", "-")
    repository.fetch()
    base = repository.base()
    repository.checkout(work, branch)
    for name, text in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text)
    for name, target in links:
        os.symlink(target, work / name)
    repository.commit(work, branch, "work")
    head = repository.text("rev-parse", branch)
    return {"branch": branch, "base": base, "head": head, "title": "t", "run": "r"}


@pytest.fixture
def owner(tmp_path):
    return own_folder(tmp_path / "empty")


def saver(owner, tmp_path, name="w"):
    return Repository(owner, tmp_path / name)


def test_a_folder_that_reaches_further_is_refused(tmp_path, monkeypatch):
    made = own_folder(tmp_path / "new")
    assert git(made, "log", "--format=%s") == "Start"
    assert own_folder(made) == made
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "a").write_text("x")
    (tmp_path / "link").symlink_to(made)
    for bad in ("/", tmp_path / "home", tmp_path / "link"):
        with pytest.raises(SystemExit):
            own_folder(bad)
    with pytest.raises(SystemExit, match="git -C .* init"):
        own_folder(tmp_path / "files")


def test_saving_never_overwrites(owner, tmp_path):
    first, second = saver(owner, tmp_path, "one"), saver(owner, tmp_path, "two")
    (tmp_path / "empty" / ".git" / "hooks" / "post-merge").write_text(
        "#!/bin/sh\ntouch ran\n"
    )
    (tmp_path / "empty" / ".git" / "hooks" / "post-merge").chmod(0o755)
    one = change(first, tmp_path, "costramesh/one", {"a.py": "a = 1\n"})
    two = change(second, tmp_path, "costramesh/two", {"b.py": "b = 2\n"})
    # A branch leaves the folder's files as they are, also with unsaved changes.
    (tmp_path / "empty" / "mine.txt").write_text("not committed")
    saved = first.save(one, "branch")
    assert saved.startswith("costramesh/one@") and first.save(one, "branch") == saved
    assert not (tmp_path / "empty" / "a.py").exists()
    with pytest.raises(GitError, match="not committed"):
        first.save(one, "main")
    (tmp_path / "empty" / "mine.txt").unlink()

    def save(pair):
        repository, item = pair
        try:
            return repository.save(item, "main")
        except GitError as problem:
            return str(problem)

    # Two agents save at once: one commit lands, the other is told why not.
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(save, [(first, one), (second, two)]))
    assert sum(answer.startswith(f"{first.base_name()}@") for answer in answers) == 1
    assert any("moved" in a or "failed" in a for a in answers)
    assert (tmp_path / "empty" / "a.py").exists() != (
        tmp_path / "empty" / "b.py"
    ).exists()
    assert not (tmp_path / "empty" / "ran").exists()


def test_a_link_out_of_the_folder_is_not_saved(owner, tmp_path):
    repository = saver(owner, tmp_path)
    for number, target in enumerate(["/etc/passwd", "../outside", ".git/config"]):
        item = change(
            repository,
            tmp_path,
            f"costramesh/l{number}",
            {"ok.txt": "x"},
            [("link", target)],
        )
        with pytest.raises(GitError, match="leads out"):
            repository.save(item, "branch")


def build(desk, folder):
    worker = working(desk, folder, "one")
    assert worker.run(once=True) == ""
    worker.lock.close()


def save_to_main(desk, folder, name, rid):
    decide(desk, rid, "accept")
    [waiting] = to_publish(desk)
    assert waiting["places"] == ["branch", "main"]
    path = f"/repository/changes/{rid}"
    body = {"decision": "publish", "head": waiting["version"]}
    refused = desk.client.post(path, headers=desk.headers, json={**body, "to": "pull"})
    assert refused.status_code == 409
    desk.client.post(
        path, headers=desk.headers, json={**body, "to": "main"}
    ).raise_for_status()
    worker = working(desk, folder, name)
    worker.register()
    publish(worker)
    worker.lock.close()  # The same folder serves the next task's worker.
    assert desk.run(rid)["changes"]["pull_url"].startswith("saved:")


def test_an_empty_folder_gets_a_tested_program(desk, tmp_path):
    folder = own_folder(tmp_path / "program")
    first = desk.ask("add", "PROGRAM")
    build(desk, folder)
    # Accepting writes nothing into the folder; saving does.
    save_to_main(desk, folder, "one", first)
    assert git(folder, "ls-files") == "add.py"
    second = desk.ask("test", "CHECK")
    build(desk, folder)
    save_to_main(desk, folder, "one", second)
    subprocess.run([sys.executable, "test_add.py"], cwd=folder, check=True)
