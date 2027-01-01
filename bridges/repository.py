"""The owner's Git repository, cloned on the owner's computer.

Each run that may write gets a branch and a worktree of its own, so two agents never share
files. Git runs here as the owner, with the owner's credentials. The tool never runs these
commands, and the server receives only commits and a diff.
"""

import contextlib
import fcntl
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from bridges import storage
from bridges.runtimes import INPUTS

DIFF = 400 * 1024
COMMITS = 100
SECONDS = 600
# Anything the tool wrote into the worktree must not make Git run a program of its choice.
SAFE = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "commit.gpgsign=false",
    "submodule.recurse=false",
)


class GitError(RuntimeError):
    """Git refused. The message is safe to show: it carries no address with a password."""


def shown(address):
    """A name for the repository without any user name, password or local path."""
    parts = urlsplit(address)
    if parts.scheme and parts.hostname:
        name = parts.hostname + parts.path
    elif match := re.fullmatch(r"(?:[\w.-]+@)?([\w.-]+):(?!/)(.+)", address):
        name = f"{match[1]}/{match[2]}"
    else:
        name = Path(address).expanduser().resolve().name
    return name.removesuffix("/").removesuffix(".git")[:200]


def clean(text):
    return re.sub(r"(\w+://)[^/\s]+@", r"\1", text)


def nested(work):
    """A repository inside the worktree. Git would run programs that its settings name."""
    for folder, folders, files in os.walk(work):
        if Path(folder) != work and any(
            name.lower() == ".git" for name in (*folders, *files)
        ):
            return str(Path(folder).relative_to(work))
    return ""


class Repository:
    def __init__(self, source, root, base="", published=False):
        local = Path(source).expanduser()
        self.local = local.resolve() if local.is_dir() else None
        self.source = str(self.local or source)
        self.folder = Path(root) / "repository.git"
        if published and self.local and (self.local / ".git").exists():
            # Pull requests go to the remote of the owner's folder. Starting from that
            # remote keeps commits that the owner has not pushed out of them.
            Path(root).mkdir(parents=True, exist_ok=True)
            remote = self.text(
                "remote", "get-url", "origin", folder=self.local / ".git", check=False
            )
            if not remote:
                raise ValueError("Pull requests need a folder with a remote, origin.")
            self.source = remote
        self.name, self.wanted = shown(self.source), base

    def git(self, *arguments, folder=None, work=None, check=True, limit=None):
        command = ["git", *(item for pair in SAFE for item in ("-c", pair))]
        command += ["--git-dir", str(folder or self.folder)]
        if work:
            command += ["--work-tree", str(work)]
        environment = {
            name: value
            for name, value in os.environ.items()
            if name != "MESH_WORKER_TOKEN"
            and name not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
        }
        environment["GIT_TERMINAL_PROMPT"] = "0"
        process = subprocess.Popen(
            [*command, *arguments],
            cwd=work or self.folder.parent,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            if limit and process.stdout:
                output = process.stdout.read(limit + 1)
                if len(output) > limit:
                    process.kill()
                    process.communicate()
                    return 0, output[:limit], True
            output_rest, errors = process.communicate(timeout=SECONDS)
            output = output + output_rest if limit else output_rest
        except subprocess.TimeoutExpired as error:
            process.kill()
            process.communicate()
            raise GitError(f"git {arguments[0]} took too long.") from error
        if check and process.returncode:
            detail = clean(errors.decode(errors="replace").strip())[-300:]
            raise GitError(f"git {arguments[0]} failed: {detail}")
        return process.returncode, output, False

    def text(self, *arguments, **values):
        return self.git(*arguments, **values)[1].decode(errors="replace").strip()

    @contextlib.contextmanager
    def locked(self):
        """Two slots of one worker share the clone."""
        self.folder.parent.mkdir(parents=True, exist_ok=True)
        with open(self.folder.parent / "repository.lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def fetch(self):
        """Clone once, then fetch. A new branch starts from what the remote has now."""
        with self.locked():
            if not (self.folder / "HEAD").exists():
                self.git("init", "--bare", "--quiet", str(self.folder))
                self.git("remote", "add", "origin", self.source)
            elif (held := self.text("remote", "get-url", "origin")) != self.source:
                if held != str(self.local):
                    raise GitError(
                        "This worker folder holds another repository. Use a new --root."
                    )
                self.git("remote", "set-url", "origin", self.source)
            # Caches the tool made are never committed, also without a .gitignore.
            storage.private(
                self.folder / "info" / "exclude",
                "".join(
                    f"{name}/\n" for name in sorted(storage.CACHES | storage.GENERATED)
                ),
            )
            self.git("fetch", "--quiet", "--prune", "origin")
            if not self.wanted:
                self.git("remote", "set-head", "origin", "--auto")

    def base(self):
        ref = f"refs/remotes/origin/{self.wanted or 'HEAD'}"
        return self.text("rev-parse", "--verify", ref + "^{commit}")

    def base_name(self):
        if self.wanted:
            return self.wanted
        head = self.text("symbolic-ref", "refs/remotes/origin/HEAD")
        return head.removeprefix("refs/remotes/origin/")

    def uncommitted(self):
        """Changes in the owner's own folder are not committed, so no task sees them."""
        if not self.local or not (self.local / ".git").exists():
            return False
        code, output, _ = self.git(
            "status",
            "--porcelain",
            folder=self.local / ".git",
            work=self.local,
            check=False,
        )
        return not code and bool(output.strip())

    def checkout(self, work, branch, write=True):
        """Give one run its folder. A folder from an earlier attempt is kept as it is."""
        with self.locked():
            if (work / ".git").is_file():
                return
            storage.remove(work)
            self.git("worktree", "prune")
            exists = not self.git(
                "rev-parse",
                "--verify",
                "--quiet",
                f"refs/heads/{branch}",
                check=False,
            )[0]
            if not write:
                self.git(
                    "worktree", "add", "--quiet", "--detach", str(work), self.base()
                )
            elif exists:
                self.git("worktree", "add", "--quiet", str(work), branch)
            else:
                self.git(
                    "worktree",
                    "add",
                    "--quiet",
                    "--no-track",
                    "-b",
                    branch,
                    str(work),
                    self.base(),
                )

    def can_save(self):
        """The owner's folder is here and is a repository with a working copy."""
        return bool(self.local and (self.local / ".git").is_dir())

    def outside(self, base, head):
        """A change that would put a link out of the folder, or another repository, in it."""
        raw = self.git(
            "diff", "--raw", "--no-renames", "-z", "--abbrev=64", base, head
        )[1].decode(errors="surrogateescape")
        fields = raw.split("\0")
        for entry, path in zip(fields[::2], fields[1::2]):
            _, mode, _, blob, _ = entry.split()
            if mode == "160000":
                return path
            if mode == "120000":
                target = self.git("cat-file", "blob", blob)[1].decode(
                    errors="surrogateescape"
                )
                end = os.path.normpath(os.path.join(os.path.dirname(path), target))
                inside = end != ".." and not end.startswith("../")
                steps = [step for step in target.split("/") if step not in ("", ".")]
                # A name on the way may be a link itself, and going up from where that
                # leads is another place than the text says.
                down = next((i for i, x in enumerate(steps) if x != ".."), len(steps))
                own = ".git" in (part.lower() for part in Path(end).parts)
                if os.path.isabs(target) or not inside or ".." in steps[down:] or own:
                    return path
        return ""

    def save(self, item, place):
        """Put the accepted state into the owner's folder as one commit, and answer where.

        A new branch, or the main branch if the folder is clean and nothing is newer.
        Nothing is merged, overwritten or forced, and no hook is run.
        """
        if not self.can_save():
            raise GitError("This worker has no folder to save into.")
        self.fetch()
        if problem := self.outside(item["base"], item["head"]):
            raise GitError(f"{problem} leads out of the folder. Nothing was saved.")
        assert self.local  # What can_save means.
        own, branch = self.local / ".git", item["branch"]
        with self.locked():
            commit = self.text(
                "-c",
                "user.name=CostraMesh agent",
                "-c",
                "user.email=agent@costramesh.invalid",
                "commit-tree",
                f"{item['head']}^{{tree}}",
                "-p",
                item["base"],
                "-m",
                f"{item['title']}\n\nCostraMesh run {item['run']}"
                + (f"\n\n{item['trailers']}" if item.get("trailers") else ""),
            )
            self.git("update-ref", "refs/costramesh/save", commit)
            there = {"folder": own, "work": self.local}
            if place == "branch":
                ref = f"refs/heads/{branch}"
                mine = self.text("log", "-1", "--format=%T %P", commit)
                held = self.text(
                    "log", "-1", "--format=%H %T %P", ref, "--", check=False, **there
                )
                if held.split(" ", 1)[1:] == [mine]:
                    # An earlier try saved it before the server heard of it.
                    return f"{branch}@{held[:12]}"
                self.git(
                    "fetch",
                    "--quiet",
                    str(self.folder),
                    f"refs/costramesh/save:refs/heads/{branch}",
                    **there,
                )
                return f"{branch}@{commit[:12]}"
            main = self.base_name()
            if self.text("symbolic-ref", "--short", "HEAD", **there) != main:
                raise GitError(f"Your folder is not on {main}. Nothing was saved.")
            if self.text("status", "--porcelain", **there):
                raise GitError(
                    "Your folder has changes that are not committed. Nothing was saved."
                )
            if self.text("rev-parse", "HEAD", **there) != item["base"]:
                raise GitError(
                    f"{main} has moved since this work started. Nothing was saved."
                )
            self.git(
                "fetch", "--quiet", str(self.folder), "refs/costramesh/save", **there
            )
            # An ignored file, such as .env, is the owner's too and is in no commit.
            self.git(
                "merge",
                "--quiet",
                "--ff-only",
                "--no-overwrite-ignore",
                commit,
                **there,
            )
            return f"{main}@{commit[:12]}"

    def state(self, work):
        """The worktree's own Git folder, found without trusting the file in `work`."""
        for folder in (self.folder / "worktrees").iterdir():
            link = (folder / "gitdir").read_text().strip()
            if Path(link) == work.resolve() / ".git":
                expected = f"gitdir: {folder.resolve()}"
                with storage.opened(work / ".git") as handle:
                    if handle.read(4096).decode().strip() != expected:
                        break
                return folder
        raise GitError("The agent changed the Git link of its folder.")

    def commit(self, work, branch, message, secrets=()):
        """Commit what the tool left on the run's branch. Nothing is pushed."""
        with self.locked():
            state = self.state(work)
            where = {"folder": state, "work": work}
            if self.text("symbolic-ref", "HEAD", **where) != f"refs/heads/{branch}":
                raise GitError("The agent left the branch of its task.")
            if inner := nested(work):
                raise GitError(f"The folder {inner} holds another Git repository.")
            self.git("add", "--all", "--", ".", f":(exclude){INPUTS}", **where)
            if not self.git("diff", "--cached", "--quiet", check=False, **where)[0]:
                return
            added = self.git(
                "diff",
                "--cached",
                "--text",
                "--no-ext-diff",
                "--no-textconv",
                **where,
            )[1]
            if any(secret.encode() in added for secret in secrets):
                self.git("reset", "--quiet", **where)
                raise GitError("A change holds a worker key. Nothing was committed.")
            identity = []
            if self.git("config", "user.email", check=False, **where)[0]:
                identity = [
                    "-c",
                    "user.name=CostraMesh agent",
                    "-c",
                    "user.email=agent@costramesh.invalid",
                ]
            self.git(
                *identity, "commit", "--quiet", "--no-verify", "-m", message, **where
            )

    def changes(self, branch, base):
        """What the branch holds beyond the commit it started from, for the server."""
        head = self.text("rev-parse", f"refs/heads/{branch}")
        fork = self.text("merge-base", base, head)
        if head == fork:
            return None
        log = self.text(
            "log",
            f"--max-count={COMMITS}",
            "--format=%H%x00%an%x00%aI%x00%s",
            f"{fork}..{head}",
        )
        commits = [
            dict(zip(("sha", "author", "date", "title"), line.split("\0")))
            for line in log.split("\n")
        ]
        _, diff, truncated = self.git(
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            fork,
            head,
            limit=DIFF,
        )
        names = self.text("diff", "--name-only", "--no-renames", "-z", fork, head)
        files = [name for name in names.split("\0") if name]
        code, output, _ = self.git(
            "merge-tree",
            "--write-tree",
            "--name-only",
            "--no-messages",
            "-z",
            self.base(),
            head,
            check=False,
        )
        conflicts = []
        if code == 1:
            conflicts = output.decode(errors="replace").strip("\0").split("\0")[1:]
        elif code:
            raise GitError("git merge-tree failed.")
        return {
            "repository": self.name,
            "branch": branch,
            "base": fork,
            "head": head,
            "commits": [
                {
                    **item,
                    "title": item["title"][:300],
                    "author": item["author"][:120],
                }
                for item in commits
            ],
            "files": files[:500],
            "conflicts": conflicts[:100],
            "diff": diff.decode(errors="replace"),
            "truncated": truncated or len(files) > 500,
        }


UNSURE = (
    "No clear answer came from GitHub, so the pull request may exist. "
    "Publishing again looks for it first."
)


class Pulls:
    """Draft pull requests on GitHub, made with the owner's token. Merging stays by hand."""

    def __init__(self, repository, token, api="https://api.github.com", name=""):
        self.name = name or repository.name.removeprefix("github.com/")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", self.name):
            raise ValueError(
                "Name the GitHub repository with --github-repo owner/name."
            )
        if not token:
            raise ValueError("Pull requests need GH_TOKEN or GITHUB_TOKEN.")
        self.repository, self.token = repository, token
        self.api = api.rstrip("/")

    def open(self, item, receipt):
        """Push the accepted state as one commit, then open the draft. Answer its address.

        Earlier attempts and steps in between were never accepted, so they stay here.
        """
        repository, branch = self.repository, item["branch"]
        repository.fetch()
        if repository.git(
            "merge-base",
            "--is-ancestor",
            item["base"],
            repository.base(),
            check=False,
        )[0]:
            # Publishing now could bring back history that was taken off the branch.
            raise GitError(
                "The base branch was rewritten since this work started. Run the task again."
            )
        remote = f"refs/remotes/origin/{branch}"
        if repository.git("rev-parse", "--verify", "--quiet", remote, check=False)[0]:
            self.push(item)
        else:
            # An earlier try pushed it. A person may have added commits since then.
            tree = repository.text("rev-parse", item["head"] + "^{tree}")
            log = repository.text("log", "--format=%T %P", remote)
            if f"{tree} {item['base']}" not in log.split("\n"):
                raise GitError("The branch exists on the remote with other content.")
        return self.draft(item, receipt)

    def push(self, item):
        repository = self.repository
        with repository.locked():
            commit = repository.text(
                "-c",
                "user.name=CostraMesh agent",
                "-c",
                "user.email=agent@costramesh.invalid",
                "commit-tree",
                f"{item['head']}^{{tree}}",
                "-p",
                item["base"],
                "-m",
                f"{item['title']}\n\nCostraMesh run {item['run']}, accepted state of {item['head']}"
                + (f"\n\n{item['trailers']}" if item.get("trailers") else ""),
            )
            repository.git(
                "push",
                "--quiet",
                # Only a new branch. Nothing on the remote is ever replaced.
                f"--force-with-lease=refs/heads/{item['branch']}:",
                "origin",
                f"{commit}:refs/heads/{item['branch']}",
            )

    def draft(self, item, receipt):
        repository, branch = self.repository, item["branch"]
        headers = {
            "Authorization": "Bearer " + self.token,
            "Accept": "application/vnd.github+json",
        }
        url = f"{self.api}/repos/{self.name}/pulls"
        with httpx.Client(timeout=60, headers=headers) as http:
            mine = {"head": f"{self.name.split('/')[0]}:{branch}"}
            # An earlier try may have opened it before its answer arrived.
            if already := self.existing(http, url, mine):
                return already
            reply = self.send(
                http,
                url,
                {
                    "title": item["title"],
                    "head": branch,
                    "base": repository.base_name(),
                    "body": item["body"].replace("{receipt}", receipt),
                    "draft": True,
                },
            )
            if reply.status_code == 422 and (already := self.existing(http, url, mine)):
                return already
        if reply.status_code >= 500:
            raise GitError(UNSURE)
        if not reply.is_success:
            raise GitError(f"GitHub refused the pull request ({reply.status_code}).")
        return reply.json()["html_url"]

    @staticmethod
    def existing(http, url, mine):
        found = http.get(url, params=mine)
        if not found.is_success:
            # Without this answer, opening one could make a second.
            raise GitError(
                f"GitHub did not say which pull requests exist ({found.status_code})."
            )
        return found.json()[0]["html_url"] if found.json() else ""

    @staticmethod
    def send(http, url, body):
        try:
            return http.post(url, json=body)
        except httpx.TransportError as problem:
            raise GitError(UNSURE) from problem


def branch_of(task, run):
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", task).strip("-")[:50] or "task"
    return f"costramesh/{name}-{str(run)[:8]}"
