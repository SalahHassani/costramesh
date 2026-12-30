"""A signed package of one commit, with a list of its contents.

    python -m release_package make-key release.key
    python -m release_package build --key release.key --out dist
    python -m release_package verify dist/costramesh-….tar.gz --public <value>

The package is a preview until somebody outside has reviewed it."""

import argparse
import hashlib
import os
import subprocess
import tarfile
from base64 import b64decode, b64encode
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ROOT = Path(__file__).resolve().parent


def public_of(key: Ed25519PrivateKey) -> str:
    return b64encode(key.public_key().public_bytes_raw()).decode()


def make_key(path: Path) -> str:
    key = Ed25519PrivateKey.generate()
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
        file.write(b64encode(key.private_bytes_raw()))
    return public_of(key)


def private(path: Path) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(b64decode(path.read_bytes()))


def git(root, *words) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *words], capture_output=True, check=True
    ).stdout


def contents(archive: Path) -> str:
    """One line for each file in the package: its digest and its name."""
    lines = []
    with tarfile.open(archive) as package:
        for member in package.getmembers():
            if member.isfile():
                data = package.extractfile(member)
                assert data  # A regular file has content.
                lines.append(
                    f"{hashlib.sha256(data.read()).hexdigest()}  {member.name}"
                )
    return "".join(line + "\n" for line in sorted(lines, key=lambda x: x[66:]))


def signed_text(archive: Path, listing: str) -> bytes:
    return (hashlib.sha256(archive.read_bytes()).hexdigest() + "\n" + listing).encode()


def build(key_file: Path, out: Path, root: Path = ROOT) -> Path:
    commit = git(root, "rev-parse", "--short", "HEAD").decode().strip()
    out.mkdir(parents=True, exist_ok=True)
    named = root / "VERSION"
    version = named.read_text().strip() + "-" if named.is_file() else ""
    archive = out / f"costramesh-{version}{commit}-preview.tar.gz"
    git(root, "archive", "--prefix=costramesh/", "-o", str(archive.resolve()), "HEAD")
    listing = contents(archive)
    signature = private(key_file).sign(signed_text(archive, listing))
    Path(f"{archive}.contents").write_text(listing)
    Path(f"{archive}.signature").write_bytes(b64encode(signature))
    return archive


def verify(archive: Path, public: str) -> int:
    """The number of files, or an error if anything differs from what was signed."""
    listing = Path(f"{archive}.contents").read_text()
    if contents(archive) != listing:
        raise ValueError("The package does not hold the files of its list.")
    try:
        Ed25519PublicKey.from_public_bytes(b64decode(public)).verify(
            b64decode(Path(f"{archive}.signature").read_bytes()),
            signed_text(archive, listing),
        )
    except InvalidSignature as error:
        raise ValueError("The signature does not fit this package.") from error
    return listing.count("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["make-key", "build", "verify"])
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--key", type=Path)
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--public", default="")
    chosen = parser.parse_args()
    if chosen.action == "make-key" and chosen.path:
        print(f"Public value: {make_key(chosen.path)}")
        print("Publish it in a place apart from the packages, such as the README.")
    elif chosen.action == "build" and chosen.key:
        print(build(chosen.key, chosen.out))
    elif chosen.action == "verify" and chosen.path and chosen.public:
        print(f"Verified {verify(chosen.path, chosen.public)} files.")
    else:
        parser.error(
            "See python -m release_package --help and docs/release-preview.md."
        )


if __name__ == "__main__":
    main()
