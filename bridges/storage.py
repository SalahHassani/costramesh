"""Files on the worker's own computer: private folders, bounded reading, safe removal.

The tool can leave anything in its folder: links, devices, huge or countless files. Every
limit here applies before content is read, and nothing follows a link.
"""

import hashlib
import os
import shutil
import stat
import time
import zipfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from uuid import UUID

MIB = 1024 * 1024
CHUNK = 256 * 1024
CACHES = {".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__"}
GENERATED = {
    ".cache",
    ".gradle",
    ".next",
    ".nox",
    ".parcel-cache",
    ".tox",
    ".turbo",
    ".venv",
    "bower_components",
    "node_modules",
}
RECEIVED_FILES = 5000
RECEIVED = 64 * MIB


@dataclass(frozen=True)
class Limits:
    files: int = 400
    file: int = 5 * MIB
    total: int = 50 * MIB
    archive: int = 5 * MIB
    depth: int = 24
    path: int = 200
    entries: int = 50_000
    seconds: float = 30


# The server keeps code in smaller files, so say so here and not after the upload.
CODE = Limits(file=512 * 1024, total=5 * MIB)


@dataclass
class Collection:
    """What the folder holds: digests by path, and what is left out with the reason."""

    files: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    stopped: str = ""

    def lost(self, known):
        """Why a tree would wrongly delete files, if it were returned as it is."""
        needed = {*known, *parents(known)}
        missing = sorted(path for path in self.skipped if path in needed)
        if self.stopped:
            return self.stopped
        return f"{missing[0]} is {self.skipped[missing[0]]}" if missing else ""


def parents(paths):
    return {
        parent.as_posix() for path in paths for parent in PurePosixPath(path).parents
    }


class TooLarge(ValueError):
    """An archive passed its limit."""


def opened(path):
    """Open a regular file without following a link or waiting for a pipe."""
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    if not stat.S_ISREG(os.fstat(handle).st_mode):
        os.close(handle)
        raise OSError(f"{path} is not a regular file.")
    return os.fdopen(handle, "rb")


def fingerprint(path, limit, secrets=()):
    """Hash a file in small parts. Return its digest, size and whether it holds a secret."""
    longest = max(map(len, secrets), default=0)
    digest, size, tail, found = hashlib.sha256(), 0, b"", False
    with opened(path) as source:
        while part := source.read(CHUNK):
            size += len(part)
            if size > limit:
                raise TooLarge
            digest.update(part)
            if longest:
                found = found or any(secret in tail + part for secret in secrets)
                tail = part[-longest:]
    return digest.hexdigest(), size, found


def collect(folder, known=(), limits=Limits(), secrets=(), ignore=()):
    """Find the regular files the agent left, within every limit."""
    result = Collection()
    kept = parents(known)
    deadline, seen, total = time.monotonic() + limits.seconds, 0, 0
    waiting = [PurePosixPath(".")]
    while waiting:
        place = waiting.pop()
        try:
            with os.scandir(folder / place) as found:
                entries = []
                for entry in found:
                    seen += 1
                    if seen > limits.entries:
                        result.stopped = f"more than {limits.entries} entries"
                        return result
                    entries.append(entry)
        except OSError:
            result.skipped[place.as_posix()] = "unreadable"
            continue
        folders = []
        for entry in sorted(entries, key=lambda item: item.name):
            if time.monotonic() > deadline:
                result.stopped = f"reading took more than {limits.seconds:g} seconds"
                return result
            label = (place / entry.name).as_posix()
            if label in ignore:
                continue
            if entry.is_symlink():
                result.skipped[label] = "a link"
            elif entry.is_dir(follow_symlinks=False):
                if entry.name in CACHES | GENERATED and label not in kept:
                    if entry.name in GENERATED:
                        result.skipped[label] = "a generated folder"
                elif len(PurePosixPath(label).parts) >= limits.depth:
                    result.skipped[label] = "too deep"
                else:
                    folders.append(PurePosixPath(label))
            elif not entry.is_file(follow_symlinks=False):
                result.skipped[label] = "not a regular file"
            elif len(label) > limits.path or not label.isprintable():
                result.skipped[label[: limits.path]] = "named in an unusable way"
            elif entry.stat(follow_symlinks=False).st_size > limits.file:
                result.skipped[label] = "too large"
            elif len(result.files) >= limits.files:
                result.stopped = f"more than {limits.files} files"
                return result
            else:
                try:
                    digest, size, leaks = fingerprint(
                        folder / label, limits.file, secrets
                    )
                except TooLarge:
                    result.skipped[label] = "too large"
                    continue
                except OSError:
                    result.skipped[label] = "unreadable"
                    continue
                if leaks:
                    result.skipped[label] = "withheld because it holds a worker key"
                    continue
                total += size
                if total > limits.total:
                    result.stopped = f"more than {limits.total // MIB} MiB in total"
                    return result
                result.files[label] = digest
        waiting += reversed(folders)
    return result


def explain(skipped, limit=12):
    """Name what was left out, without letting a long list push out the rest."""
    parts = [f"{path} ({reason})" for path, reason in sorted(skipped.items())]
    more = len(parts) - limit
    return ", ".join(parts[:limit]) + (f" and {more} more" if more > 0 else "")


class Bounded:
    """A file that refuses to grow past a limit."""

    def __init__(self, target, limit):
        self.target, self.limit = target, limit

    def write(self, data):
        if self.target.tell() + len(data) > self.limit:
            size, self.limit = self.limit, 2**63  # Closing the archive still writes.
            raise TooLarge(f"the archive is larger than {size // MIB} MiB")
        return self.target.write(data)

    def __getattr__(self, name):
        return getattr(self.target, name)


def pack(folder, files, target, limits=Limits()):
    """Write an archive to disk in small parts. Refuse content that changed meanwhile."""
    private(target, b"")
    with (
        open(target, "r+b") as raw,
        zipfile.ZipFile(Bounded(raw, limits.archive), "w", zipfile.ZIP_DEFLATED) as out,  # type: ignore[arg-type]
    ):
        for path, expected in sorted(files.items()):
            digest, item = hashlib.sha256(), zipfile.ZipInfo(path)
            item.compress_type = zipfile.ZIP_DEFLATED
            with opened(folder / path) as source, out.open(item, "w") as entry:
                while part := source.read(CHUNK):
                    digest.update(part)
                    entry.write(part)
            if digest.hexdigest() != expected:
                raise ValueError(f"{path} changed while it was read.")
    return target


def unpack(source, folder):
    """Write an archive from the server into an empty folder. Return the digests."""
    files = {}
    if folder.is_symlink():
        raise ValueError("The target folder is a link.")
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if (
            len(entries) > RECEIVED_FILES
            or sum(item.file_size for item in entries) > RECEIVED
        ):
            raise ValueError("The server sent too much.")
        for item in entries:
            path = PurePosixPath(item.filename)
            if path.is_absolute() or ".." in path.parts or item.is_dir():
                raise ValueError("The server sent an unsafe path.")
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(item) as given, open(target, "wb") as out:
                while part := given.read(CHUNK):
                    digest.update(part)
                    out.write(part)
            files[path.as_posix()] = digest.hexdigest()
    return files


def private(path, data):
    """Write a file that only this user can read, never through a link."""
    path.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(path, flags, 0o600), "wb") as out:
        out.write(data if isinstance(data, bytes) else data.encode())


def own_folder(path):
    """Accept only a real folder of this user, and close it to everyone else."""
    details = path.lstat()
    if not stat.S_ISDIR(details.st_mode):
        raise PermissionError(f"{path} is not a folder, or it is a link.")
    if details.st_uid != os.geteuid():
        raise PermissionError(f"{path} belongs to another user.")
    if stat.S_IMODE(details.st_mode) & 0o077:
        path.chmod(0o700)


def prepare_root(path):
    """Open the worker's folder. Refuse one that others control or that holds other files."""
    path = Path(os.path.abspath(path))
    try:
        path.mkdir(parents=True, mode=0o700)
    except FileExistsError:
        own = path.lstat()
        if stat.S_ISDIR(own.st_mode) and own.st_uid == os.geteuid():
            names = {item.name for item in path.iterdir()}
            if names and not names & {"instance", "worker.lock"}:
                raise PermissionError(
                    f"{path} holds other files. Choose a new folder for the worker."
                ) from None
        own_folder(path)
    path = path.resolve()
    for parent in path.parents:
        details = parent.stat()
        if (
            details.st_mode & stat.S_IWOTH
            and not details.st_mode & stat.S_ISVTX
            or details.st_uid not in (0, os.geteuid())
        ):
            raise PermissionError(f"Other users can replace folders in {parent}.")
    for name in ("runs", "usage"):
        with suppress(FileExistsError):
            (path / name).mkdir(mode=0o700)
        own_folder(path / name)
    return path


def credential_file(path):
    """Read a key only from a private, regular file of this user."""
    try:
        source = opened(path)
    except OSError as error:
        raise PermissionError(f"{path} must be a regular file, not a link.") from error
    with source:
        details = os.fstat(source.fileno())
        if details.st_uid != os.geteuid():
            raise PermissionError(f"{path} belongs to another user.")
        if stat.S_IMODE(details.st_mode) & 0o077:
            raise PermissionError(f"Only you should be able to read {path}.")
        return source.read(4096).decode().strip()


def usage(folder, limit=None):
    """Disk space below a folder. Stop counting once it is over the limit."""
    size, waiting = 0, [folder]
    while waiting and (limit is None or size <= limit):
        with suppress(OSError), os.scandir(waiting.pop()) as entries:
            for entry in entries:
                with suppress(OSError):
                    size += entry.stat(follow_symlinks=False).st_blocks * 512
                    if entry.is_dir(follow_symlinks=False):
                        waiting.append(Path(entry.path))
    return size


def remove(folder):
    """Remove a folder tree without following links, also when parts are read only."""

    def retry(function, path, _error):
        with suppress(OSError):
            os.chmod(os.path.dirname(path), 0o700)
            if not os.path.islink(path) and os.path.isdir(path):
                os.chmod(path, 0o700)
                shutil.rmtree(path, ignore_errors=True)
            else:
                function(path)

    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder, onexc=retry)


def finished_runs(root, active):
    """Folders this worker made for earlier runs, oldest first. Anything else stays."""
    found = []
    for entry in os.scandir(root / "runs"):
        try:
            known = str(UUID(entry.name)) == entry.name
        except ValueError:
            continue
        if known and entry.name not in active and entry.is_dir(follow_symlinks=False):
            found.append((entry.stat(follow_symlinks=False).st_mtime, Path(entry.path)))
    return [(when, path) for when, path in sorted(found)]


def tidy(root, active, keep_seconds, limit):
    """Apply the retention time, then the total limit. Return the space still in use."""
    sizes = []
    for when, path in finished_runs(root, active):
        if when < time.time() - keep_seconds:
            remove(path)
        else:
            sizes.append((path, usage(path)))
    total = usage(root)
    for path, size in sizes:
        if total <= limit:
            break
        remove(path)
        total -= size
    return total
