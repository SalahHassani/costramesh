"""The shape of the code: no module may import its way back to itself, and each package
keeps to what it may import."""

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTSIDE = {"tests", "examples", "sdk", "node_modules"}
# core stands alone and security on core. The three parts of the domain use each other, but
# module by module without a cycle. Nothing below imports web.
DOMAIN = {"core", "security", "knowledge", "agents", "missions"}
MAY_IMPORT = {
    "core": {"core"},
    "security": {"core", "security"},
    "knowledge": DOMAIN,
    "agents": DOMAIN,
    "missions": DOMAIN,
    "web": DOMAIN | {"web"},
}
# The commands and the server at the top put the application together, so no package may
# import them. These two hold a format and a calculation that a command shares.
SHARED_ROOT = {"verify_receipt", "efficiency"}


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


def test_packages_keep_their_boundaries():
    found = modules()
    crossed = []
    for name, path in found.items():
        package = name.split(".")[0]
        if package not in MAY_IMPORT:
            continue
        for target in imports(path, found):
            top = target.split(".")[0]
            if top not in MAY_IMPORT[package] and top not in SHARED_ROOT:
                crossed.append(f"{name} -> {target}")
    assert not crossed, ", ".join(sorted(crossed))


def test_every_hook_is_provided():
    """What a lower module calls upwards must have been handed down when the server loads."""
    code = "import server, sys; from core import hooks; sys.exit(', '.join(hooks.missing()) or 0)"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)


if __name__ == "__main__":
    found = cycle()
    sys.exit("Import cycle: " + " -> ".join(found) if found else 0)
