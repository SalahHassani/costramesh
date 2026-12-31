"""Disposable Git worktrees for the synthetic notice project only."""

import ast
import hashlib
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

FILES = {
    "notice/format.py": "def title(name: str) -> str:\n    return name.strip()\n",
    "notice/render.py": "from notice.format import title\n\ndef render(name: str) -> str:\n    return title(name)\n",
    "checks/test_notice.py": 'from notice.render import render\n\ndef test_notice():\n    assert render(" Garden ") == "Garden"\n',
}
SCOPES = sorted(set(FILES) | {"notice/", "checks/"})


def overlaps(a, b):
    return (
        a == b
        or (a.endswith("/") and b.startswith(a))
        or (b.endswith("/") and a.startswith(b))
    )


def analyze(files):
    """Report direct named imports inside this fixture. Do not import submitted code."""
    definitions = {}
    imports: list[tuple[str, str, str]] = []
    for path, text in files.items():
        if len(text.encode()) > 8192 or "\x00" in text:
            raise ValueError("Use UTF-8 source up to 8 KiB per file.")
        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f"Invalid Python source in {path}") from exc
        definitions[path] = {
            n.name
            for n in tree.body
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                source = node.module.replace(".", "/") + ".py"
                if source in FILES:
                    imports.extend((path, source, a.name) for a in node.names)
    return [
        {
            "caller": caller,
            "source": source,
            "symbol": symbol,
            "missing": symbol not in definitions[source],
        }
        for caller, source, symbol in imports
    ]


def build(files, path, text, lease):
    if set(files) != set(FILES) or path not in FILES:
        raise ValueError("Unknown fixture path.")
    if files[path] == text:
        raise ValueError("Edit the file before staging.")
    deps = analyze({**files, path: text})
    with TemporaryDirectory(prefix="mesh-code-") as tmp:
        root = Path(tmp)
        repo = root / "base"
        repo.mkdir()
        work = root / "work"
        env = {
            "PATH": os.defpath,
            "HOME": tmp,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }

        def git(*args, cwd=repo):
            return subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "user.name=CostraMesh",
                    "-c",
                    "user.email=fixture@example.invalid",
                    *args,
                ],
                cwd=cwd,
                env=env,
                check=True,
                timeout=8,
                capture_output=True,
            ).stdout.decode()

        git("init", "--quiet", "--template=")
        for name, content in files.items():
            f = repo / name
            f.parent.mkdir(exist_ok=True)
            with f.open("x", encoding="utf-8") as handle:
                handle.write(content)
        git("add", "--", *sorted(FILES))
        git("commit", "-qm", "Fixture snapshot")
        base = git("rev-parse", "HEAD").strip()
        branch = "codex/task-" + hashlib.sha256(lease.encode()).hexdigest()[:16]
        git("worktree", "add", "--quiet", "-b", branch, str(work), base)
        target = work / path
        if target.is_symlink() or target.resolve() != target or not target.is_file():
            raise ValueError("Unsafe fixture path.")
        target.write_text(text, encoding="utf-8")
        patch = git(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--full-index",
            "--",
            path,
            cwd=work,
        )
        if not patch:
            raise ValueError("No Git changes.")
        return {
            "base": base,
            "branch": branch,
            "diff": patch,
            "digest": hashlib.sha256(patch.encode()).hexdigest(),
            "dependencies": deps,
        }
