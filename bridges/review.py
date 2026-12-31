"""Operator-only review of a downloaded notice patch against a trusted local Git repository."""

import argparse
import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from missions.git_fixture import FILES, analyze


def prepare(source: Path, patch: bytes, dest: Path):
    if not source.is_dir() or dest.exists() or len(patch) > 65536:
        raise ValueError(
            "Choose a local repository, a new destination and a small patch"
        )
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }

    def git(*args, cwd=dest, data=None):
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=cwd,
            input=data,
            env=env,
            capture_output=True,
            timeout=60,
            check=True,
        ).stdout

    git(
        "clone",
        "--quiet",
        "--no-local",
        "--no-checkout",
        "--template=",
        "--",
        str(source.resolve()),
        str(dest.resolve()),
        cwd=source,
    )
    base = git("rev-parse", "HEAD").decode().strip()
    git("read-tree", base)
    git("apply", "--cached", "--whitespace=nowarn", "-", data=patch)
    path = git("diff", "--cached", "--name-only", "-z").decode()
    if path not in [p + "\0" for p in FILES]:
        raise ValueError("Expected one notice file")
    files = {}
    for p in FILES:
        if not git("ls-files", "-s", "--", p).startswith(b"100644 "):
            raise ValueError("Expected regular notice files")
        files[p] = git("show", ":" + p).decode()
    if any(d["missing"] for d in analyze(files)):
        raise ValueError("Broken notice import")
    diff = git("diff", "--cached", "--full-index", "--no-ext-diff", "--no-textconv")
    digest = hashlib.sha256(base.encode() + diff).hexdigest()
    branch = "codex/notice-" + digest[:16]
    git("switch", "-c", branch)
    git("checkout-index", "-a")
    git(
        "-c",
        "user.name=CostraMesh",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "Review notice change",
    )
    return base, branch, digest, diff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("patch", type=Path)
    parser.add_argument(
        "--github", help="owner/repository on github.com, default branch must be main"
    )
    parser.add_argument(
        "--approve", help="exact owner/repository@digest printed by the preview"
    )
    parser.add_argument(
        "--test-image", help="local Python container image pinned by sha256"
    )
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "review"
        base, branch, digest, diff = prepare(args.repo, args.patch.read_bytes(), dest)
        print(base, branch, ascii(diff.decode()))
        if args.test_image:
            if not re.fullmatch("sha256:[a-f0-9]{64}", args.test_image):
                parser.error("Use a local image ID")
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--pull=never",
                    "--network=none",
                    "--read-only",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--pids-limit=32",
                    "--memory=128m",
                    "--cpus=1",
                    "--user=65534:65534",
                    "-v",
                    str(dest) + ":/src:ro",
                    "-w",
                    "/src",
                    args.test_image,
                    "python",
                    "-B",
                    "-m",
                    "pytest",
                    "-p",
                    "no:cacheprovider",
                    "checks/test_notice.py",
                ],
                check=True,
                timeout=45,
            )
        if args.github:
            if not re.fullmatch(
                r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*", args.github
            ):
                parser.error("Invalid GitHub target")
            token = args.github + "@" + digest
            print("Draft PR target", args.github, "main", "approval", token)
            if args.approve is None:
                return
            if args.approve != token:
                parser.error("Review changed or approval mismatched")
            url = "https://github.com/" + args.github + ".git"
            if subprocess.check_output(
                ["git", "ls-remote", url, "refs/heads/main"], cwd=dest
            ).split()[:1] != [base.encode()]:
                parser.error("Remote base changed")
            subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "push",
                    "--force-with-lease=refs/heads/" + branch + ":",
                    url,
                    "HEAD:refs/heads/" + branch,
                ],
                cwd=dest,
                check=True,
            )
            subprocess.run(
                [
                    "gh",
                    "pr",
                    "create",
                    "--repo",
                    "github.com/" + args.github,
                    "--draft",
                    "--base",
                    "main",
                    "--head",
                    branch,
                    "--title",
                    "Review notice change",
                    "--body",
                    "Reviewed fixture diff " + digest,
                ],
                cwd=dest,
                check=True,
            )


if __name__ == "__main__":
    main()
