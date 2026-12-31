"""What the worker reads, keeps and removes on its own computer."""

import io
import os
import stat
import time
import zipfile
from uuid import uuid4

import pytest
from gateway_worker import archive
from office_team import start, task
from test_external_worker import desk  # noqa: F401

from bridges import storage
from bridges import worker as supervisor
from bridges.storage import MIB, Limits, collect
from missions import workspaces


def write(folder, **files):
    for name, data in files.items():
        path = folder / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def test_limits_apply_before_content_is_read(tmp_path, monkeypatch):
    read = []
    original = storage.fingerprint

    def watched(path, *rest):
        read.append(path)
        return original(path, *rest)

    monkeypatch.setattr(storage, "fingerprint", watched)
    for number in range(30):
        write(tmp_path, **{f"f{number:02}": b"x" * 1000})
    found = collect(tmp_path, limits=Limits(files=5))
    assert (len(found.files), found.stopped, len(read)) == (5, "more than 5 files", 5)
    assert "in total" in collect(tmp_path, limits=Limits(total=2500)).stopped
    assert "entries" in collect(tmp_path, limits=Limits(entries=9)).stopped
    assert "seconds" in collect(tmp_path, limits=Limits(seconds=-1)).stopped
    read.clear()
    (tmp_path / "sparse").open("wb").truncate(20 * 1024 * MIB)
    found = collect(tmp_path)
    assert found.skipped == {"sparse": "too large"}
    assert tmp_path / "sparse" not in read


def test_unusual_entries_are_named_and_never_followed(tmp_path):
    outside, folder = tmp_path / "outside", tmp_path / "work"
    write(outside, secret=b"private")
    write(
        folder,
        ok=b"1",
        a__b__c=b"deep",
        node_modules__x__index=b"1",
        key=b"before cmw_secret after",
    )
    (folder / "__pycache__").mkdir()
    (folder / "link").symlink_to(outside / "secret")
    (folder / "folder").symlink_to(outside)
    os.mkfifo(folder / "pipe")
    (folder / ("long" * 60)).write_bytes(b"1")
    found = collect(folder, limits=Limits(depth=2), secrets=(b"cmw_secret",))
    assert "ok" in found.files and "key" not in found.files
    reasons = {name[:12]: reason for name, reason in found.skipped.items()}
    assert reasons == {
        "link": "a link",
        "folder": "a link",
        "pipe": "not a regular file",
        "a/b": "too deep",
        "node_modules": "a generated folder",
        "longlonglong": "named in an unusable way",
        "key": "withheld because it holds a worker key",
    }


def test_a_key_is_found_across_two_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "CHUNK", 8)
    write(tmp_path, a=b"12345cmw_secret890")
    assert "key" in collect(tmp_path, secrets=(b"cmw_secret",)).skipped["a"]


def test_a_known_folder_is_kept_even_when_it_looks_generated(tmp_path):
    write(tmp_path, node_modules__own=b"1")
    assert collect(tmp_path, {"node_modules/own": "x"}).files
    (tmp_path / "node_modules").rename(tmp_path / "moved")
    (tmp_path / "node_modules").symlink_to(tmp_path / "moved")
    found = collect(tmp_path, {"node_modules/own": "x"})
    assert found.lost({"node_modules/own": "x"}) == "node_modules is a link"


def test_archives_are_bounded_and_match_what_was_checked(tmp_path):
    folder, target = tmp_path / "work", tmp_path / "out.zip"
    write(folder, a=os.urandom(2 * MIB), b__c=b"text")
    files = collect(folder).files
    storage.pack(folder, files, target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert storage.unpack(target, tmp_path / "copy") == files
    with pytest.raises(storage.TooLarge, match="larger than 1 MiB"):
        storage.pack(folder, files, target, Limits(archive=MIB))
    write(folder, b__c=b"changed")
    with pytest.raises(ValueError, match="changed"):
        storage.pack(folder, files, target)


def test_archives_from_the_server_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "RECEIVED", MIB)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("zeros", b"0" * 2 * MIB)
    assert len(data.getvalue()) < 10_000
    with pytest.raises(ValueError, match="too much"):
        storage.unpack(data, tmp_path / "a")
    monkeypatch.setattr(storage, "RECEIVED_FILES", 1)
    small = io.BytesIO(archive(a="1", b="2"))
    with pytest.raises(ValueError, match="too much"):
        storage.unpack(small, tmp_path / "b")
    (tmp_path / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="link"):
        storage.unpack(io.BytesIO(archive(a="1")), tmp_path / "link")


def test_the_worker_folder_must_be_private(tmp_path):
    loose = tmp_path / "loose"
    loose.mkdir()
    loose.chmod(0o777)
    assert stat.S_IMODE(storage.prepare_root(loose).stat().st_mode) == 0o700
    (loose / "instance").write_text("")
    (loose / "runs").chmod(0o755)
    assert storage.prepare_root(loose) == loose
    assert stat.S_IMODE((loose / "runs").stat().st_mode) == 0o700
    link = tmp_path / "link"
    link.symlink_to(loose)
    other = tmp_path / "documents"
    write(other, letter=b"mine")
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    file = tmp_path / "file"
    file.write_text("")
    for path, message in (
        (link, "link"),
        (file, "not a folder"),
        (other, "other files"),
        (shared / "agent", "Other users"),
    ):
        with pytest.raises(PermissionError, match=message):
            storage.prepare_root(path)
    assert stat.S_IMODE(other.stat().st_mode) != 0o700


def test_a_folder_or_key_of_another_user_is_refused(tmp_path, monkeypatch):
    root, key = tmp_path / "root", tmp_path / "key"
    root.mkdir()
    key.write_text("cmw_x\n")
    key.chmod(0o600)
    assert storage.credential_file(key) == "cmw_x"
    monkeypatch.setattr(os, "geteuid", lambda: 12345)
    for check in (storage.own_folder, storage.prepare_root):
        with pytest.raises(PermissionError, match="another user"):
            check(root)
    with pytest.raises(PermissionError, match="another user"):
        storage.credential_file(key)


def test_a_key_file_must_be_a_private_regular_file(tmp_path):
    key = tmp_path / "key"
    key.write_text("cmw_x")
    key.chmod(0o600)
    link, pipe = tmp_path / "link", tmp_path / "pipe"
    link.symlink_to(key)
    os.mkfifo(pipe)
    for path in (link, pipe, tmp_path, tmp_path / "missing"):
        with pytest.raises(PermissionError, match="regular file"):
            storage.credential_file(path)
    key.chmod(0o640)
    with pytest.raises(PermissionError, match="Only you"):
        storage.credential_file(key)


def test_cleanup_removes_only_finished_runs_of_this_worker(tmp_path):
    root = storage.prepare_root(tmp_path / "root")
    outside = tmp_path / "outside"
    write(outside, keep=b"1")
    old, active, new, late = (str(uuid4()) for _ in range(4))
    for name in (old, active, new, late, "notes", "not-a-run"):
        write(root / "runs" / name, data=os.urandom(MIB))
    linked = root / "runs" / str(uuid4())
    linked.symlink_to(outside)
    (root / "runs" / old / "locked").mkdir()
    write(root / "runs" / old / "locked", file=b"1")
    (root / "runs" / old / "locked").chmod(0o500)
    (root / "runs" / old / "away").symlink_to(outside)
    for name, age in ((old, 9000), (active, 9000), (new, 200), (late, 100)):
        os.utime(root / "runs" / name, (time.time() - age,) * 2)
    storage.tidy(root, {active}, 3600, 100 * MIB)
    left = {item.name for item in (root / "runs").iterdir()}
    assert left == {active, new, late, "notes", "not-a-run", linked.name}
    # The total limit takes the oldest finished run first.
    storage.tidy(root, {active}, 3600, int(4.5 * MIB))
    left = {item.name for item in (root / "runs").iterdir()}
    assert left == {active, late, "notes", "not-a-run", linked.name}
    assert (outside / "keep").exists()


def code(desk, key, instructions, **files):  # noqa: F811
    client, headers = desk.client, desk.headers
    project = client.post(
        f"/projects?name={key}", headers=headers, content=archive(**files)
    ).json()["id"]
    task(client, headers, key, desk.aid, instructions=instructions)
    body = {"task": key, "agent": desk.aid, "profile": "python"}
    wid = client.post(
        f"/projects/{project}/workspaces", headers=headers, json=body
    ).json()["id"]
    return start(client, headers, key, allow_provider=True), wid


def test_an_incomplete_tree_never_deletes_files(desk):  # noqa: F811
    """A file over the limit stays unchanged on the server and is named."""
    rid, wid = code(desk, "grow", "GROW", app_py="print(1)\n", b_py="2\n")
    desk.worker().run(once=True)
    submission = desk.run(rid)["checkpoint"]["submission"]
    assert "app.py is too large" in submission["limitations"]
    detail = desk.client.get(f"/projects/workspaces/{wid}", headers=desk.headers).json()
    assert detail["changes"] == []


def test_files_in_a_generated_folder_of_the_project_survive(desk):  # noqa: F811
    rid, wid = code(desk, "edit", "EDIT", app_py="1\n", node_modules__own_py="2\n")
    desk.worker().run(once=True)
    assert desk.run(rid)["state"] == "verifying"
    detail = desk.client.get(f"/projects/workspaces/{wid}", headers=desk.headers).json()
    assert [(row["path"], row["change"]) for row in detail["changes"]] == [
        ("app.py", "modified")
    ]


def test_a_run_that_fills_the_disk_is_stopped(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(supervisor, "DISK_SECONDS", 0.2)
    rid = desk.ask("fill", "FILL the disk")
    disk = supervisor.Disk(run=4 * MIB, total=100 * MIB)
    desk.worker(disk=disk).run(once=True)
    run = desk.run(rid)
    assert (run["state"], run["checkpoint"]["reason"]) == (
        "failed",
        "The run used more than 4 MiB of disk space.",
    )


def test_a_full_folder_takes_no_new_work(desk):  # noqa: F811
    worker = desk.worker(disk=supervisor.Disk(total=2 * MIB))
    write(worker.root, other=os.urandom(3 * MIB))
    assert not worker.room_for_work()
    (worker.root / "other").unlink()
    assert worker.room_for_work()
    worker.lock.close()


def test_a_link_left_for_the_inputs_is_not_followed(desk, tmp_path):  # noqa: F811
    worker = desk.worker()
    target, folder = tmp_path / "target", tmp_path / "work"
    write(target, keep=b"1")
    folder.mkdir()
    (folder / supervisor.INPUTS).symlink_to(target)
    job = supervisor.Job({"inputs": ["a"], "run": str(uuid4())})

    class Reply:
        content = archive(new="1")

        def raise_for_status(self):
            return self

    worker.ask = lambda *_args, **_values: Reply()
    worker.add_inputs(job, folder)
    assert [path.name for path in target.iterdir()] == ["keep"]
    assert (folder / supervisor.INPUTS / "new").exists()
    worker.lock.close()


def test_the_server_refuses_large_bodies_from_unknown_callers(client):
    body = b"x" * (7 * MIB)
    for path in ("/sandboxes", "/gateway/worker/claim", "/membership/requests"):
        reply = client.post(
            path, content=body, headers={"Content-Type": "application/json"}
        )
        assert reply.status_code == 413, path


def test_the_server_checks_archives_itself():
    from fastapi import HTTPException

    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as out:
        for number in range(20):
            out.writestr(f"{number}.py", b"0" * 500_000)
    link = io.BytesIO()
    with zipfile.ZipFile(link, "w") as out:
        item = zipfile.ZipInfo("a.py")
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        out.writestr(item, "/etc/passwd")
    many = archive(**{f"f{number}": "1" for number in range(401)})
    cases = (
        bomb.getvalue(),
        link.getvalue(),
        many,
        b"not a zip",
        archive(a__b="1", a="2"),
    )
    for data in cases:
        with pytest.raises(HTTPException):
            workspaces.unpack(data)
