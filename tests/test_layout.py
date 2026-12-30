"""The shape of the code: no module may import its way back to itself."""

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTSIDE = {"tests", "examples", "sdk", "node_modules"}


def modules():
    found = {}
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).with_suffix("").parts
        if parts[0] not in OUTSIDE and not parts[0].startswith("."):
            found[".".join(parts).removesuffix(".__init__")] = path
    return found


def imports(path, found):
    """Also the imports inside functions: a cycle hidden there is still a cycle."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names if name.name in found)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for name in node.names:
                full = f"{node.module}.{name.name}"
                target = full if full in found else node.module
                if target in found:
                    yield target


def cycle():
    found = modules()
    graph = {name: set(imports(path, found)) - {name} for name, path in found.items()}
    done: set[str] = set()

    def walk(name, path):
        if name in path:
            return path[path.index(name) :] + [name]
        if name not in done:
            for target in sorted(graph[name]):
                if result := walk(target, path + [name]):
                    return result
            done.add(name)
        return None

    for name in sorted(graph):
        if result := walk(name, []):
            return result
    return None


def test_no_import_cycle():
    found = cycle()
    assert not found, " -> ".join(found)


def test_every_hook_is_provided():
    """What a lower module calls upwards must have been handed down when the server loads."""
    code = "import server, sys, hooks; sys.exit(', '.join(hooks.missing()) or 0)"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)


if __name__ == "__main__":
    found = cycle()
    sys.exit("Import cycle: " + " -> ".join(found) if found else 0)
