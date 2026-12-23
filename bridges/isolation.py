"""Run a tool in a container that sees one run and nothing else of this computer.

The container has no network. Its only way out is a socket to a small proxy in the worker
process, which connects to named hosts and writes down each attempt. The limits belong to
the container engine and the worker, so the tool cannot lift them.
"""

import contextlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from bridges import storage

ENGINES = ("docker", "podman")
IMAGE = re.compile(r"(?:[a-zA-Z0-9._:/-]+@)?sha256:[a-f0-9]{64}")
HOST = re.compile(r"(?=.{1,253}$)[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")
WORK, STATE, NET = "/work", "/home/agent", "/run/costramesh"
ENTRY = Path(__file__).with_name("container_entry.mjs")
LABEL = "costramesh.worker"
CONNECTIONS = 32
IDLE = 900
HEAD = 8192


@dataclass(frozen=True)
class Container:
    """The operator's settings for isolated runs."""

    engine: str
    image: str
    hosts: frozenset[str] = frozenset()
    secrets: tuple[str, ...] = ()
    memory: int = 4096
    cpus: float = 2
    processes: int = 512

    @classmethod
    def configure(cls, engine, image, **values):
        if engine not in ENGINES:
            raise ValueError("Choose docker or podman.")
        binary = shutil.which(engine)
        if not binary:
            raise FileNotFoundError(f"{engine} was not found.")
        if not IMAGE.fullmatch(image):
            raise ValueError("Name the image by its sha256 digest, not by a tag.")
        if os.getuid() == 0:
            raise ValueError("Start an isolated worker as an ordinary user, not root.")
        for host in values.get("hosts", ()):
            if not HOST.fullmatch(host):
                raise ValueError(f"{host} is not a host name.")
        for name in values.get("secrets", ()):
            if not NAME.fullmatch(name):
                raise ValueError(f"{name} is not a variable name.")
        return cls(binary, image, **values)

    def environment(self):
        """What the engine's own command needs, and the secrets the operator named."""
        kept = ("PATH", "HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME")
        found = {name: os.environ[name] for name in kept if name in os.environ}
        # A remote engine could not mount this computer's folders.
        if os.getenv("DOCKER_HOST", "").startswith("unix://"):
            found["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
        for name in self.secrets:
            if name in os.environ:
                found[name] = os.environ[name]
        return found

    def arguments(self, name, label, mounts=(), secrets=False):
        """The fixed part of every start: no privileges, no network, bounded resources."""
        user, group = os.getuid(), os.getgid()
        given = [
            self.engine,
            "run",
            "--rm",
            "--init",
            "--interactive",
            f"--name={name}",
            f"--label={LABEL}={label}",
            "--pull=never",
            "--log-driver=none",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--pids-limit={self.processes}",
            f"--memory={self.memory}m",
            f"--memory-swap={self.memory}m",
            f"--cpus={self.cpus}",
            "--ulimit=nofile=4096:4096",
            "--ulimit=core=0:0",
            f"--user={user}:{group}",
            "--hostname=agent",
            "--tmpfs=/tmp:rw,nosuid,nodev,size=536870912,mode=1777",
        ]
        if Path(self.engine).name == "podman":
            given.append("--userns=keep-id")
        for source, target, mode in mounts:
            if "," in str(source):
                raise ValueError("The worker folder's path cannot contain a comma.")
            bind = f"type=bind,source={source},destination={target}"
            given += ["--mount", bind + (",readonly" if mode == "ro" else "")]
        if secrets:
            # The engine takes the value from its environment, so no process list shows it.
            given += [f"--env={name}" for name in self.secrets if name in os.environ]
        return given

    def ask(self, *arguments):
        """A short question to the tool in the image, without any mount or secret."""
        name = "costramesh-ask-" + os.urandom(8).hex()
        try:
            return subprocess.run(
                [
                    *self.arguments(name, "question"),
                    "--env=HOME=/tmp",
                    f"--entrypoint={arguments[0]}",
                    self.image,
                    *arguments[1:],
                ],
                env=self.environment(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        finally:
            self.remove(name)

    def remove(self, *names):
        if names:
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(
                    [self.engine, "rm", "--force", *names],
                    env=self.environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=60,
                    check=False,
                )

    def clear(self, label):
        """Remove containers that outlived an earlier worker with this identity."""
        listed = subprocess.run(
            [self.engine, "ps", "-aq", f"--filter=label={LABEL}={label}"],
            env=self.environment(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if listed.returncode:
            raise RuntimeError(f"{Path(self.engine).name} does not answer.")
        self.remove(*listed.stdout.split())


class Cell:
    """One run's container, with its proxy and private files. Removed when the run ends."""

    def __init__(self, container, run, label, home, access):
        self.container, self.label, self.home = container, label, home
        self.access = access
        self.name = f"costramesh-run-{run}-{os.urandom(4).hex()}"

    def __enter__(self):
        # The path of a socket is short, whatever the worker folder is called.
        self.folder = Path(tempfile.mkdtemp(prefix="costramesh-"))
        try:
            user = f"agent:x:{os.getuid()}:{os.getgid()}::{STATE}:/bin/sh\n"
            (self.folder / "passwd").write_text(user)
            (self.folder / "net").mkdir(mode=0o700)
            state = self.home / "state"
            if state.is_symlink() or not state.is_dir():
                storage.remove(state)
                state.mkdir(mode=0o700)
            self.proxy = Proxy(
                self.folder / "net" / "proxy.sock",
                self.container.hosts,
                self.home / "network.jsonl",
            )
        except BaseException:
            shutil.rmtree(self.folder, ignore_errors=True)
            raise
        return self

    def __exit__(self, *_):
        self.container.remove(self.name)
        self.proxy.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def command(self, arguments):
        mode = "rw" if self.access == "write" else "ro"
        mounts = [
            (self.home / "work", WORK, mode),
            (self.home / "state", STATE, "rw"),
            (self.folder / "net", NET, "ro"),
            (self.folder / "passwd", "/etc/passwd", "ro"),
            (ENTRY, "/run/container_entry.mjs", "ro"),
        ]
        schema = self.home / "report.schema.json"
        if schema.exists():
            mounts.append((schema, "/run/report.schema.json", "ro"))
        fixed = {
            "HOME": STATE,
            "LANG": "C.UTF-8",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }
        return [
            *self.container.arguments(self.name, self.label, mounts, secrets=True),
            *(f"--env={name}={value}" for name, value in fixed.items()),
            f"--workdir={WORK}",
            "--entrypoint=node",
            self.container.image,
            "/run/container_entry.mjs",
            f"{NET}/proxy.sock",
            *arguments,
        ]


def public_address(host, port):
    """Resolve here and connect to that answer, so a name cannot lead inside the network."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for family, _, _, _, address in found:
        if not ipaddress.ip_address(address[0]).is_global:
            raise PermissionError("The name leads to a private address.")
    return found[0][0], found[0][4]


class Proxy:
    """Forwards encrypted connections to the allowed hosts, port 443 only."""

    def __init__(self, path, hosts, log):
        self.hosts, self.log = frozenset(hosts), log
        self.blocked: set[str] = set()
        self.open: set[socket.socket] = set()
        self.lock = threading.Lock()
        self.closed = False
        self.places = threading.BoundedSemaphore(CONNECTIONS)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        path.chmod(0o600)
        self.listener.listen(CONNECTIONS)
        self.thread = threading.Thread(target=self.accept, daemon=True)
        self.thread.start()

    def accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            if self.closed or not self.places.acquire(blocking=False):
                client.close()
                continue
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def close(self):
        with self.lock:
            self.closed = True
            waiting = list(self.open)
        with contextlib.suppress(OSError):
            self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()
        for item in waiting:
            with contextlib.suppress(OSError):
                item.shutdown(socket.SHUT_RDWR)
        self.thread.join(5)

    def note(self, **values):
        line = json.dumps({"time": round(time.time(), 3), **values}) + "\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
        with (
            self.lock,
            contextlib.suppress(OSError),
            os.fdopen(os.open(self.log, flags, 0o600), "a") as log,
        ):
            if log.tell() < storage.MIB:
                log.write(line)

    def serve(self, client):
        upstream = None
        with self.lock:
            self.open.add(client)
        try:
            client.settimeout(30)
            head = b""
            while b"\r\n\r\n" not in head:
                part = client.recv(1024)
                if not part or len(head) > HEAD:
                    return
                head += part
            head, early = head.split(b"\r\n\r\n", 1)
            asked = re.fullmatch(
                r"CONNECT ([^\s:]{1,253}):(\d{1,5}) HTTP/1\.[01]",
                head.split(b"\r\n", 1)[0].decode("latin-1"),
            )
            host = asked[1].lower().rstrip(".") if asked else "unknown"
            if not asked or host not in self.hosts or asked[2] != "443":
                with self.lock:
                    if len(self.blocked) < 20:
                        self.blocked.add(host[:100])
                self.note(host=host[:253], allowed=False)
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                family, address = public_address(host, 443)
                upstream = socket.socket(family, socket.SOCK_STREAM)
                upstream.settimeout(30)
                upstream.connect(address)
            except OSError as error:
                self.note(host=host, allowed=True, error=str(error)[:200])
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            with self.lock:
                self.open.add(upstream)
                if self.closed:
                    return
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            upstream.sendall(early)
            sent, received = self.relay(client, upstream)
            self.note(
                host=host, allowed=True, sent=sent + len(early), received=received
            )
        except OSError:
            pass
        finally:
            with self.lock:
                self.open -= {client, upstream}
            client.close()
            if upstream:
                upstream.close()
            self.places.release()

    def relay(self, client, upstream):
        """Copy both ways until each side has finished or nothing moves any more."""
        counts = [0, 0]

        def copy(source, target, place):
            with contextlib.suppress(OSError):
                while part := source.recv(65536):
                    target.sendall(part)
                    counts[place] += len(part)
            with contextlib.suppress(OSError):
                target.shutdown(socket.SHUT_WR)

        client.settimeout(IDLE)
        upstream.settimeout(IDLE)
        back = threading.Thread(target=copy, args=(upstream, client, 1), daemon=True)
        back.start()
        copy(client, upstream, 0)
        back.join()
        return counts
