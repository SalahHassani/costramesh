"""M94: CI runs every browser check, and the server installs only what it runs with."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
TOOLS = {"pytest", "mypy", "ruff", "playwright"}


def pins(name):
    lines = (ROOT / name).read_text().split("\n")
    return [
        re.split("[=<>]", line)[0].lower().replace("_", "-")
        for line in lines
        if line and not line.startswith(("#", "-r "))
    ]


def test_ci_runs_every_browser_check():
    workflow = (ROOT / ".github/workflows/test.yml").read_text()
    missing = [
        path.stem
        for path in sorted(ROOT.glob("examples/*browser.py"))
        if f"-m examples.{path.stem}\n" not in workflow
    ]
    assert not missing


def test_the_server_installs_no_development_tools():
    assert not TOOLS & set(pins("requirements.txt"))
    assert TOOLS <= set(pins("requirements-dev.txt"))
    assert "requirements-dev" not in (ROOT / "Dockerfile").read_text()


def test_every_dependency_is_pinned_once():
    every = pins("requirements.txt") + pins("requirements-dev.txt")
    assert sorted({name for name in every if every.count(name) > 1}) == []
    for name in ("requirements.txt", "requirements-dev.txt"):
        for line in (ROOT / name).read_text().split("\n"):
            assert not line or line.startswith(("#", "-r ")) or "==" in line, line
