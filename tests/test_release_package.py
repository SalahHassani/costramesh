"""M90: a package says what is in it, and any change to it shows."""

import shutil
import subprocess

import pytest

import release_package


def test_a_package_verifies_and_a_changed_one_does_not(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("one\n")
    for words in (
        ["init", "-q"],
        ["add", "a.txt"],
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "a"],
    ):
        subprocess.run(["git", "-C", str(source), *words], check=True)
    public = release_package.make_key(tmp_path / "key")
    archive = release_package.build(tmp_path / "key", tmp_path / "dist", source)
    assert release_package.verify(archive, public) == 1
    (source / "VERSION").write_text("9.9.9\n")
    named = release_package.build(tmp_path / "key", tmp_path / "named", source)
    assert named.name.startswith("costramesh-9.9.9-")
    other = release_package.make_key(tmp_path / "other")
    with pytest.raises(ValueError):
        release_package.verify(archive, other)
    changed = tmp_path / "dist" / "changed.tar.gz"
    shutil.copy(archive, changed)
    for end in (".contents", ".signature"):
        shutil.copy(f"{archive}{end}", f"{changed}{end}")
    changed.write_bytes(changed.read_bytes() + b"x")
    with pytest.raises(ValueError):
        release_package.verify(changed, public)
