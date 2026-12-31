"""Lose a whole installation and bring it back. Needs Docker with Compose, and no model.

Runs deploy/production twice on this computer. The second one gets nothing from the
first except one sealed backup, its key and the vault key, as a second host would.

python -m examples.disaster
"""

import json
import os
import socket
import ssl
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from core import sealing

PLACE = Path(__file__).resolve().parents[1] / "deploy" / "production"
DOMAIN = "mesh.test"
IMAGE = os.getenv("MESH_IMAGE", "costramesh:local")
SECRET = "not-a-real-provider-key"
PYTHON = (".venv/bin/python", "-m")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def as_root(folder, *command):
    """Files of the container accounts belong to others, so a container handles them."""
    return subprocess.run(
        ["docker", "run", "--rm", "--user", "0", "--network", "none", "-w", "/place"]
        + ["-v", f"{folder}:/place", "-v", f"{PLACE}:/deploy:ro", IMAGE, *command],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout


class Host:
    """One installation with its own project, volumes, secrets and ports."""

    def __init__(self, folder, recipient=""):
        self.folder = folder
        folder.mkdir()
        self.http, self.https = free_port(), free_port()
        self.authority = folder / "root.crt"
        self.environment = {
            **os.environ,
            "MESH_PROJECT": f"mesh-drill-{uuid4().hex[:8]}",
            "MESH_IMAGE": IMAGE,
            "MESH_DOMAIN": DOMAIN,
            "MESH_CADDY_OPTIONS": "local_certs",
            "MESH_HTTP_PORT": f"127.0.0.1:{self.http}",
            "MESH_HTTPS_PORT": f"127.0.0.1:{self.https}",
            "MESH_SECRETS": str(folder / "secrets"),
            "MESH_BACKUPS": str(folder / "backups"),
            "MESH_AUDIT": str(folder / "audit"),
            "MESH_API_COPIES": "2",
            "MESH_BACKUP_RECIPIENT": recipient,
        }
        as_root(folder, "sh", "/deploy/secrets.sh")

    def code(self):
        return as_root(self.folder, "cat", "/place/secrets/creation_code")

    def compose(self, *words, check=True):
        done = subprocess.run(
            ["docker", "compose", "-f", PLACE / "compose.yaml", *words],
            check=False,
            env=self.environment,
            capture_output=True,
            text=True,
        )
        if check and done.returncode:
            raise RuntimeError(f"compose {words[0]} failed:\n{done.stderr[-3000:]}")
        return done

    def start(self):
        self.compose("up", "-d", "--no-build", "--wait", "proxy", "app", "worker")
        source = "proxy:/data/caddy/pki/authorities/local/root.crt"
        for _ in range(30):
            if not self.compose(
                "cp", source, str(self.authority), check=False
            ).returncode:
                break
            time.sleep(1)
        self.authority.chmod(0o644)
        self.context = ssl.create_default_context(cafile=str(self.authority))
        self.web = httpx.Client(
            base_url=f"https://127.0.0.1:{self.https}",
            headers={"Host": DOMAIN},
            verify=self.context,
            timeout=20,
            trust_env=False,
        )

    def __call__(self, method, path, **values):
        return self.web.request(
            method, path, extensions={"sni_hostname": DOMAIN}, **values
        )

    def page(self, origin=f"https://{DOMAIN}"):
        plain = socket.create_connection(("127.0.0.1", self.https), timeout=20)
        return connect(
            f"wss://{DOMAIN}/stream",
            sock=plain,
            ssl=self.context,
            origin=origin,
            proxy=None,
        )

    def join(self, room):
        with self.page() as page:
            page.send(
                json.dumps(
                    {
                        "sandbox_id": room["sandbox_id"],
                        "name": "Alex",
                        "human": True,
                        "api_key": room["api_key"],
                        "capabilities": ["tasks", "mission-events"],
                    }
                )
            )
            yield {"Authorization": json.loads(page.recv())["authorization"]}

    def doctor(self):
        """The codes of all problems that the operator's check finds."""
        done = self.compose(
            *("run", "--rm", "--no-deps", "-T"),
            *("-v", f"{self.authority}:/root.crt:ro", "-e", "SSL_CERT_FILE=/root.crt"),
            *("doctor", *PYTHON, "doctor", "--url", f"https://{DOMAIN}"),
            *("--backups", "/backups", "--json"),
            check=False,
        )
        try:
            found = json.loads(done.stdout.splitlines()[-1])
        except (IndexError, ValueError):
            raise RuntimeError(
                "The check did not run:\n" + done.stderr[-3000:]
            ) from None
        return {entry["code"] for entry in found if entry["level"] == "problem"}

    def lose(self):
        self.compose("down", "-v", "--timeout", "5", check=False)
        as_root(self.folder, "sh", "-c", "cd /place; rm -rf secrets backups audit")


def expect(name, right, detail=""):
    print(f"{'ok  ' if right else 'FAIL'} {name}{f' ({detail})' if detail else ''}")
    if not right:
        raise SystemExit(1)


def until(check, seconds=60):
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


def ready(host, path="/ready"):
    try:
        return host("GET", path).status_code == 200
    except httpx.HTTPError:
        return False


def access(host):
    published = host.compose("ps", "--format", "json").stdout.splitlines()
    ports = {
        row["Service"]: [p["PublishedPort"] for p in row["Publishers"] or []]
        for row in map(json.loads, published)
    }
    opened = {name for name, listed in ports.items() if any(listed)}
    expect("only the proxy has open ports", opened == {"proxy"}, ", ".join(opened))
    plain = httpx.get(
        f"http://127.0.0.1:{host.http}/ready", headers={"Host": DOMAIN}, trust_env=False
    )
    expect(
        "plain HTTP leads to TLS",
        plain.headers.get("location", "").startswith(f"https://{DOMAIN}"),
    )
    answer = host("GET", "/ready", headers={"X-Forwarded-For": "203.0.113.9"})
    expect(
        "TLS answer asks for TLS next time",
        "strict-transport-security" in answer.headers,
    )
    logged = host.compose("logs", "app").stdout
    expect("a visitor cannot choose its address", "203.0.113.9" not in logged)
    addresses = {
        line.split("INFO:")[1].split(":")[0].strip()
        for line in logged.splitlines()
        if '"GET /ready' in line
    } - {"127.0.0.1"}
    expect(
        "the API sees the visitor, not the proxy",
        bool(addresses) and "172.30.87.2" not in addresses,
    )
    try:
        with host.page(origin="https://elsewhere.test"):
            refused = False
    except InvalidStatus as error:
        refused = error.response.status_code == 403
    expect("a page of another site cannot connect", refused)
    wrong = host("GET", "/operations/state", headers={"Authorization": "Bearer none"})
    expect("a wrong key is refused", wrong.status_code in (401, 403))


def fill(host):
    room = host(
        "POST",
        "/sandboxes",
        headers={"X-Creation-Code": host.code()},
        json={"security": "key", "name": "Alex", "persistent": True},
    ).json()
    for headers in host.join(room):
        host(
            "PUT",
            "/plan/mission",
            headers=headers,
            json={"revision": 0, "objective": "Survive the loss of a host"},
        ).raise_for_status()
        host(
            "POST",
            "/files",
            headers={**headers, "X-Filename": "report.bin"},
            content=bytes(range(256)) * 4096,
        ).raise_for_status()
        owner = {**headers, "X-Owner": room["owner"]}
        plugin = next(
            p
            for p in host("GET", "/plugins", headers=owner).json()["plugins"]
            if p["id"] == "hosted"
        )
        host(
            "PUT",
            "/plugins/hosted",
            headers=owner,
            json={"version": 1, "permissions": plugin["permissions"], "enabled": True},
        ).raise_for_status()
        host(
            "PUT", "/vault/hosted", headers={**owner, "X-Provider-Key": SECRET}
        ).raise_for_status()
    return room


def agents(host, room):
    for headers in host.join(room):
        return [a["name"] for a in host("GET", "/agents", headers=headers).json()]


def hire(host, room, name):
    for headers in host.join(room):
        host("POST", "/agents", headers=headers, json={"name": name}).raise_for_status()


def main():
    with tempfile.TemporaryDirectory(prefix="mesh-drill-") as place:
        root = Path(place)
        safe = root / "elsewhere"
        safe.mkdir()
        hosts = []
        try:
            # The key that opens backups is made where the server never sees it.
            recipient = sealing.make_key(safe / "backup_key")
            first = Host(root / "first", recipient)
            hosts.append(first)
            first.start()
            access(first)
            room = fill(first)
            copies(first, room)
            hire(first, room, "Before")
            first.compose("up", "-d", "--no-build", "backup")
            made = until(
                lambda: "made and verified" in first.compose("logs", "backup").stdout,
                120,
            )
            log = first.compose("logs", "backup")
            expect(
                "a backup was made and proven by restoring it",
                made,
                "" if made else log.stdout[-2000:],
            )
            expect("the check finds no problem", first.doctor() == set())

            first.compose("stop", "worker")
            expect("a stopped worker is noticed", first.doctor() == {"workers"})
            first.compose("start", "worker")
            expect(
                "the worker comes back", until(lambda: ready(first, "/worker-ready"))
            )
            first.compose("restart", "db")
            expect("the API survives a database restart", until(lambda: ready(first)))

            hire(first, room, "After")
            first.compose("exec", "-T", "app", *PYTHON, "audit_chain", "checkpoint")
            as_root(
                root,
                "sh",
                "-c",
                "cp -a first/backups first/audit first/secrets elsewhere/",
            )
            first.lose()
            began = time.monotonic()
            print("     the first host is gone, with its database, volumes and secrets")

            second = Host(root / "second")
            hosts.append(second)
            second.compose("up", "-d", "--no-build", "--wait", "db")
            as_root(root, "sh", "-c", "cp -a elsewhere/backups/. second/backups/")
            newest = max(p.name for p in listing(root, "elsewhere/backups"))
            expect(
                "the backup is sealed",
                {p.name for p in listing(root, f"elsewhere/backups/{newest}")}
                == {"database.sealed", "manifest.json"},
            )
            as_root(root, "sh", "-c", "chmod 444 elsewhere/backup_key")
            second.compose(
                *("run", "--rm", "--no-deps", "-T"),
                *("-v", f"{safe / 'backup_key'}:/key:ro", "backup", *PYTHON),
                *("recovery", "restore", "--archive", f"/backups/{newest}"),
                *("--key", "/key"),
            )
            second.start()
            expect("a wrong vault key is noticed", "vault-key" in second.doctor())
            as_root(
                root,
                "sh",
                "-c",
                "cp -a elsewhere/secrets/vault_key elsewhere/secrets/audit_key"
                " second/secrets/ && cp -a elsewhere/audit/. second/audit/",
            )
            second.compose(
                *(
                    "up",
                    "-d",
                    "--no-build",
                    "--wait",
                    "--force-recreate",
                    "app",
                    "worker",
                )
            )
            expect(
                "the second host works", until(lambda: ready(second, "/worker-ready"))
            )
            took = time.monotonic() - began
            expect("the check finds no problem there", second.doctor() == set())
            order = {"sandbox_id": room["sandbox_id"], "owner": room["owner"]}
            order |= {"action": "recover", "name": "Alex"}
            fresh = second("POST", "/admin", json=order).raise_for_status().json()
            expect("a key from before the loss is refused", not enters(second, room))
            room["api_key"] = fresh["api_key"]
            expect("the owner has a new key", enters(second, room))
            names = agents(second, room)
            expect("work before the backup is there", "Before" in names)
            expect("work after the backup is lost, as documented", "After" not in names)
            access(second)
            hire(second, room, "Later")
            expect("the sandbox can go on", "Later" in agents(second, room))
            audit(second)
            print(f"Recovered in {took:.0f} s from the loss to a working second host.")
        finally:
            for host in hosts:
                host.lose()
            as_root(root, "sh", "-c", "rm -rf elsewhere")


def audit(host):
    """The copies outlive the host. They are whole, and show what the backup lacks."""
    run = ("exec", "-T", "app", *PYTHON, "audit_chain")
    host.compose(*run, "checkpoint")
    whole = host.compose(*run, "check", "/audit", check=False)
    expect("the copies of the audit records are whole", whole.returncode == 0)
    compared = host.compose(*run, "verify", "--copies", "/audit", check=False)
    found = json.loads(compared.stdout)
    expect(
        "the restored records fit together",
        all(item["intact"] for item in found["sandboxes"].values()),
    )
    expect("a copy shows what happened after the backup", found["not_in_database"])


def enters(host, room):
    try:
        return any(True for _ in host.join(room))
    except ConnectionClosed:
        return False


def copies(host, room):
    """Two copies of the API behind one address, and one of them leaves."""
    names = host.compose("ps", "-q", "app").stdout.split()
    expect("two copies of the API run", len(names) == 2)
    for headers in host.join(room):
        codes = {host("GET", "/agents", headers=headers).status_code for _ in range(12)}
        expect("a session works with both", codes == {200})
    subprocess.run(["docker", "stop", names[0]], check=True, capture_output=True)
    expect("the address still answers", all(ready(host) for _ in range(10)))
    expect("a page connects to the other", enters(host, room))
    subprocess.run(["docker", "start", names[0]], check=True, capture_output=True)
    host.compose("up", "-d", "--no-build", "--wait", "app")


def listing(root, folder):
    done = subprocess.run(
        ["docker", "run", "--rm", "--user", "0", "--network", "none"]
        + ["-v", f"{root}:/place:ro", IMAGE, "ls", f"/place/{folder}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return [Path(name) for name in done.stdout.split()]


if __name__ == "__main__":
    main()
