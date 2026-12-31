import subprocess

from bridges.review import prepare
from missions.git_fixture import FILES, build


def test_local_review(tmp_path):
    source = tmp_path / "source"
    source.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=source)

    git("init", "-q", "--template=")
    for name, value in FILES.items():
        file = source / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(value)
    git("add", ".")
    git(
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.invalid",
        "commit",
        "-qm",
        "base",
    )
    path = "notice/format.py"
    patch = build(FILES, path, FILES[path] + "# reviewed\n", "lease")["diff"].encode()
    dest = tmp_path / "copy"
    base, branch, digest, diff = prepare(source, patch, dest)
    assert base == git("rev-parse", "HEAD").decode().strip()
    assert digest[:16] in branch and diff == patch
    assert (dest / path).read_text().endswith("# reviewed\n")
    assert not git("status", "--porcelain")
