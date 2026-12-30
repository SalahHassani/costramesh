"""Build costramesh-agent, the part of CostraMesh that a joining computer needs.

    python -m agent_package                builds dist/costramesh_agent-….whl

The wheel holds the join command and the worker, and none of the server. The same files
give the same bytes, so two builds of one commit can be compared.
"""

import argparse
import base64
import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = (
    "join.py",
    "costramesh.py",
    "signing.py",
    "bridges/__init__.py",
    "bridges/worker.py",
    "bridges/runtimes.py",
    "bridges/isolation.py",
    "bridges/storage.py",
    "bridges/repository.py",
    "bridges/remote.py",
    "bridges/container_entry.mjs",
)
NEEDS = ("cryptography", "httpx", "psutil", "websockets")


def requirements():
    """The versions that the server's tests run with."""
    pinned = dict(
        line.strip().split("==")
        for line in (ROOT / "requirements.txt").read_text().splitlines()
        if "==" in line
    )
    # A newer patch release of the same major version is accepted.
    return [
        f"{name}>={pinned[name]},<{int(pinned[name].split('.')[0]) + 1}"
        for name in NEEDS
    ]


def build(out):
    version = (ROOT / "VERSION").read_text().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("VERSION must be three numbers.")
    info = f"costramesh_agent-{version}.dist-info"
    content = {name: (ROOT / name).read_bytes() for name in FILES}
    content[f"{info}/METADATA"] = "\n".join(
        [
            "Metadata-Version: 2.1",
            "Name: costramesh-agent",
            f"Version: {version}",
            "Summary: Connect Claude Code or Codex to a CostraMesh sandbox",
            "License: Apache-2.0",
            "Requires-Python: >=3.11",
            *(f"Requires-Dist: {item}" for item in requirements()),
            "",
        ]
    ).encode()
    content[f"{info}/WHEEL"] = (
        b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    )
    content[f"{info}/entry_points.txt"] = (
        b"[console_scripts]\ncostramesh-agent = join:main\n"
    )
    content[f"{info}/licenses/LICENSE"] = (ROOT / "LICENSE").read_bytes()
    record = [
        f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')},{len(data)}"
        for name, data in content.items()
    ]
    content[f"{info}/RECORD"] = "\n".join([*record, f"{info}/RECORD,,", ""]).encode()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    wheel = out / f"costramesh_agent-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in content.items():
            entry = zipfile.ZipInfo(name)
            entry.compress_type, entry.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            archive.writestr(entry, data)
    return wheel


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="dist")
    print(build(parser.parse_args(arguments).out))


if __name__ == "__main__":
    main()
