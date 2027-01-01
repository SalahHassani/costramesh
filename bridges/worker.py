"""Run a local command line agent as one external agent of one CostraMesh sandbox.

The worker makes outbound requests only. It claims a run, starts the tool in a folder of
its own, reports progress, and returns files and one report. The tool never receives the
worker credential.
"""

import argparse
import contextlib
import fcntl
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import httpx
import psutil  # type: ignore[import-untyped]

from bridges import isolation, storage
from bridges.repository import GitError, Pulls, Repository, branch_of
from bridges.runtimes import (
    INPUTS,
    RUNTIMES,
    Execution,
    Options,
    environment,
    short,
)

SINGLE_FILES = 20
NOTE_SECONDS = 5
LINE = 8 * 1024 * 1024
LOG = 5 * 1024 * 1024
DISK_SECONDS = 10
PULL_SECONDS = 30
LOAD_SECONDS = 2
# The tool gets this as an argument, so it must not look like an option.
SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")


@dataclass(frozen=True)
class Disk:
    """How much of this computer the worker may fill, and for how long."""

    run: int = 2048 * storage.MIB
    total: int = 10240 * storage.MIB
    keep_days: float = 14


@dataclass(frozen=True)
class Load:
    """How much one run without a container may use. Zero means no limit."""

    memory: int = 0
    processes: int = 0


class Refused(Exception):
    """The credential no longer opens the sandbox."""


class Lost(Exception):
    """The run belongs to someone else now, or was stopped."""


def address(url):
    """Accept the server address other clients use. Require TLS away from this computer."""
    parts = urlsplit(url)
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme, parts.scheme)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if scheme not in ("http", "https") or not parts.netloc or parts.username:
        raise ValueError("Give the server address as http or https.")
    if scheme == "http" and not local:
        raise ValueError("Use https for a server on another computer.")
    return f"{scheme}://{parts.netloc}"


class Gateway:
    def __init__(self, http, token, secrets=()):
        self.http, self.token = http, token
        # Short values are settings, and removing them would damage ordinary text.
        self.secrets = (token, *(item for item in secrets if len(item) >= 16))

    def clean(self, value):
        """Remove credentials from anything the tool may have printed."""
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[removed]")
            return value.replace("\0", "")
        if isinstance(value, dict):
            return {key: self.clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        return value

    def send(self, method, path, job=None, **values):
        headers = {
            "Authorization": "Bearer " + self.token,
            **values.pop("headers", {}),
        }
        if job:
            headers["X-Lease"] = job["lease"]
        if "json" in values:
            values["json"] = self.clean(values["json"])
        reply = self.http.request(
            method, "/gateway/worker/" + path, headers=headers, **values
        )
        if reply.status_code == 401:
            raise Refused("The worker credential is not valid any more.")
        if reply.status_code == 410:
            raise Refused(
                "Another worker took over this identity. Give each worker its own folder."
            )
        return reply

    def patient(self, method, path, job=None, stopped=lambda: False, **values):
        """Repeat a request that has its own key until the server answers."""
        delay = 1
        while True:
            try:
                reply = self.send(method, path, job, **values)
                if reply.status_code < 500:
                    return reply
            except httpx.TransportError:
                pass
            if stopped():
                raise Lost("The run was stopped.")
            time.sleep(delay)
            delay = min(delay * 2, 20)


class Job:
    """One claimed run and the process that works on it."""

    def __init__(self, data, grace=0.0):
        self.data, self.grace = data, grace
        self.process = None
        self.stopped = threading.Event()
        self.reason = ""
        self.renewed = time.monotonic()
        self.lock = threading.Lock()

    def stop(self, reason):
        with self.lock:
            if not self.stopped.is_set():
                self.reason = reason
                self.stopped.set()
            process = self.process
        if process:
            end_group(process.pid, self.grace)

    def begin(self, process):
        with self.lock:
            self.process = process
            stopped = self.stopped.is_set()
        if stopped:
            end_group(process.pid)


def running(process):
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def family(pid):
    """The processes of a tool, also those that left its group but kept their parent."""
    found = {}
    with contextlib.suppress(psutil.Error):
        found = {item.pid: item for item in psutil.Process(pid).children(True)}
    for item in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            if os.getpgid(item.pid) == pid:
                found[item.pid] = item
    return [item for item in found.values() if running(item)]


def end_group(pid, grace=0.0):
    """Stop the tool and everything it started."""
    others = family(pid)
    if grace:
        with contextlib.suppress(psutil.Error, OSError):
            leader = psutil.Process(pid)
            os.kill(pid, signal.SIGTERM)
            limit = time.monotonic() + grace
            while running(leader) and time.monotonic() < limit:
                time.sleep(0.05)
    end_processes(pid)
    for item in others:
        with contextlib.suppress(psutil.Error):
            if running(item):
                item.kill()


def end_processes(pid):
    for sign, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(pid, sign)
        except (ProcessLookupError, PermissionError):
            return
        limit = time.monotonic() + wait
        while time.monotonic() < limit:
            if not group_alive(pid):
                return
            time.sleep(0.05)


def group_alive(pid):
    for process in psutil.process_iter():
        try:
            if (
                os.getpgid(process.pid) == pid
                and process.status() != psutil.STATUS_ZOMBIE
            ):
                return True
        except (psutil.Error, OSError):
            continue
    return False


class Worker:
    def __init__(
        self,
        gateway,
        runtime,
        root,
        options,
        *,
        slots=1,
        timeout=1800,
        extra=(),
        disk=Disk(),
        load=Load(),
        repository=None,
        pulls=None,
    ):
        self.gateway, self.runtime, self.options = gateway, runtime, options
        self.container = runtime.container
        self.root = root = storage.prepare_root(root)
        self.slots, self.timeout, self.extra = slots, timeout, extra
        self.disk, self.full = disk, False
        self.load = load
        self.repository = repository
        self.pulls, self.published = pulls, 0.0
        self.failed: dict[str, str] = {}  # Publications that failed, and why.
        self.process = str(uuid4())
        self.jobs: dict[str, Job] = {}
        self.finished = threading.Event()
        self.failure = ""
        self.beating = 20
        self.accepts: list[str] = []
        self.lease = 90
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        # Held until the worker ends.
        self.lock = os.fdopen(os.open(root / "worker.lock", flags, 0o600), "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.lock.close()
            raise RuntimeError("Another worker already uses this folder.") from error
        self.instance = self.identity()

    def identity(self):
        """The same folder reconnects as the same worker."""
        path = self.root / "instance"
        if path.exists():
            with storage.opened(path) as source:
                return str(UUID(source.read(100).decode().strip()))
        value = str(uuid4())
        storage.private(path, value)
        return value

    def say(self, text):
        print(self.gateway.clean(text), file=sys.stderr, flush=True)

    def features(self):
        """What this worker and its tool can do. The server decides what they may do."""
        return [
            *self.runtime.common,
            *self.runtime.features,
            *(["run.isolated"] if self.container else []),
            *(
                ["commands.run"]
                if self.container or self.runtime.contained or self.options.commands
                else []
            ),
            *(["repository.publish"] if self.pulls else []),
            *(
                ["repository.save"]
                if self.repository and self.repository.can_save()
                else []
            ),
        ]

    def register(self):
        reply = self.gateway.patient(
            "POST",
            "register",
            stopped=self.finished.is_set,
            json={
                "instance": self.instance,
                "process": self.process,
                "runtime": self.runtime.name,
                "version": self.runtime.version(),
                "environment": {
                    "system": sys.platform,
                    "isolation": "container" if self.container else "none",
                    "commands": "in the container"
                    if self.container
                    else "in its own sandbox"
                    if self.runtime.contained
                    else "allowed"
                    if self.options.commands
                    else "off",
                    "model": self.options.model or "tool default",
                    **self.runtime.describe(),
                },
                "capabilities": self.features(),
                "slots": self.slots,
            },
        )
        reply.raise_for_status()
        answer = reply.json()
        self.beating, self.lease = answer["heartbeat_seconds"], answer["lease_seconds"]
        self.accepts = answer.get("accepts") or []
        self.say(f"Connected as {answer['agent']['name']} with {self.runtime.name}.")

    def recover(self):
        """End tools that outlived an earlier worker. Their runs were released."""
        if self.container:
            self.container.clear(self.instance)
        for path in (self.root / "runs").glob("*/process.json"):
            try:
                saved = json.loads(path.read_text())
                process = psutil.Process(saved["pid"])
                if abs(process.create_time() - saved["started"]) < 1:
                    end_group(saved["pid"])
            except (psutil.Error, ValueError, KeyError):
                pass
            path.unlink(missing_ok=True)

    def room_for_work(self):
        """Remove old runs. Take no new work while the folder is over its limit."""
        used = storage.tidy(
            self.root,
            set(self.jobs),
            self.disk.keep_days * 86400,
            self.disk.total,
        )
        full = used > self.disk.total
        if full and not self.full:
            self.say(
                "The worker folder is full. It takes no new work until a run ends."
            )
        self.full = full
        return not full

    def stop(self, reason, failed=False):
        if failed:
            self.failure = reason
        self.finished.set()
        for job in list(self.jobs.values()):
            job.stop(reason)

    def pulse(self):
        while not self.finished.wait(self.beating):
            jobs = dict(self.jobs)
            try:
                reply = self.gateway.send(
                    "POST",
                    "heartbeat",
                    json={
                        "instance": self.instance,
                        "process": self.process,
                        "runs": [
                            {"run": rid, "lease": job.data["lease"]}
                            for rid, job in jobs.items()
                        ],
                    },
                )
                if reply.status_code == 200:
                    for item in reply.json()["runs"]:
                        if item["continue"]:
                            jobs[item["run"]].renewed = time.monotonic()
                            if item.get("seconds"):
                                jobs[item["run"]].data["limits"]["seconds"] = item[
                                    "seconds"
                                ]
                        else:
                            jobs[item["run"]].stop(item["reason"])
            except Refused as error:
                self.stop(str(error), failed=True)
                return
            except httpx.TransportError:
                pass
            for job in jobs.values():
                if time.monotonic() - job.renewed > self.lease:
                    job.stop("The server could not be reached before the lease ended.")

    def publish(self):
        """Open the pull requests and make the saves that a person asked for, of changes
        this computer holds."""
        saves = self.repository and self.repository.can_save()
        if not (self.pulls or saves) or "repository.pulls" not in self.accepts:
            return
        if time.monotonic() - self.published < PULL_SECONDS:
            return
        self.published = time.monotonic()
        try:
            reply = self.gateway.send("GET", "pulls")
            for item in reply.json() if reply.is_success else []:
                if item["repository"] != self.repository.name:
                    continue
                attempt = f"{item['run']}:{item.get('attempt')}"
                if error := self.failed.get(attempt):
                    # The server still lists it, so it never got to know of the failure.
                    self.gateway.send(
                        "POST", f"pulls/{item['run']}", json={"url": "", "error": error}
                    )
                    continue
                if self.repository.git(
                    "cat-file", "-e", item["head"] + "^{commit}", check=False
                )[0]:
                    continue  # Another computer made it.
                url, error = "", ""
                receipt = (
                    f"{self.gateway.http.base_url}".rstrip("/") + "/#run=" + item["run"]
                )
                try:
                    if item.get("to", "pull") != "pull":
                        url = "saved:" + self.repository.save(item, item["to"])
                        self.say(f"Saved to your folder: {url[6:]}")
                    elif not self.pulls:
                        raise ValueError("This worker does not open pull requests.")
                    else:
                        url = self.pulls.open(item, receipt)
                        self.say(f"Opened a draft pull request: {url}")
                except (GitError, httpx.HTTPError, ValueError, KeyError) as problem:
                    error = short(str(problem), 300)
                    error = error or "The pull request could not be opened."
                    self.failed[attempt] = error
                    self.say(f"Could not open a pull request. {error}")
                self.gateway.send(
                    "POST", f"pulls/{item['run']}", json={"url": url, "error": error}
                )
        except (httpx.TransportError, ValueError):
            pass  # The next look tries again.

    def run(self, once=False):
        """Claim work until stopped. Waiting for work never starts the tool."""
        self.recover()
        threads: list[threading.Thread] = []
        delay, key = 2.0, uuid4().hex
        try:
            self.register()
            self.send_old_usage()
            threading.Thread(target=self.pulse, daemon=True).start()
            ready, busy = self.room_for_work(), 0
            while not self.finished.is_set():
                threads = [thread for thread in threads if thread.is_alive()]
                self.publish()
                data = None
                if not ready or len(threads) != busy:
                    ready, busy = self.room_for_work(), len(threads)
                if ready and len(threads) < self.slots:
                    try:
                        reply = self.gateway.send(
                            "POST",
                            "claim",
                            json={
                                "instance": self.instance,
                                "process": self.process,
                                "key": key,
                            },
                        )
                        if reply.status_code < 500:
                            key = uuid4().hex
                            data = reply.json() if reply.is_success else None
                            if reply.status_code == 409:
                                self.register()
                    except httpx.TransportError:
                        delay = max(delay, 5.0)
                if data:
                    delay = 2.0
                    job = Job(data, self.runtime.grace)
                    self.jobs[data["run"]] = job
                    thread = threading.Thread(target=self.work, args=(job,))
                    thread.start()
                    threads.append(thread)
                    busy = len(threads)
                    if once:
                        break
                    continue
                self.finished.wait(delay)
                delay = min(delay * 1.3, 10.0)
            for thread in threads:
                thread.join()
        except Refused as error:
            self.stop(str(error), failed=True)
        except KeyboardInterrupt:
            self.stop("The worker was stopped by its operator.")
        finally:
            for thread in threads:
                thread.join()
            self.finished.set()
            self.lock.close()
        return self.failure

    def work(self, job):
        rid = job.data["run"]
        self.say(f"Started {job.data['task']}, attempt {job.data['attempt']}.")
        try:
            self.execute(job)
            self.say(f"Finished {job.data['task']}.")
        except (Lost, Refused) as error:
            self.say(f"Stopped {job.data['task']}. {error}")
            if self.finished.is_set() and not isinstance(error, Refused):
                self.give_back(job, str(error))
        except Exception as error:  # noqa: BLE001 - one run must not end the worker
            self.say(f"Could not finish {job.data['task']}. {error}")
            self.give_back(job, "The worker could not complete this attempt.")
        finally:
            # The age of a run counts from its end.
            with contextlib.suppress(OSError):
                os.utime(self.root / "runs" / str(UUID(rid)))
            self.jobs.pop(rid, None)

    def give_back(self, job, reason, retry=True):
        try:
            self.gateway.send(
                "POST",
                f"runs/{job.data['run']}/stop",
                job.data,
                json={"key": uuid4().hex, "reason": short(reason, 200), "retry": retry},
            )
        except (httpx.TransportError, Refused):
            pass  # The lease ends by itself.

    def ask(self, job, method, action, **values):
        reply = self.gateway.patient(
            method,
            f"runs/{job.data['run']}/{action}",
            job.data,
            job.stopped.is_set,
            **values,
        )
        if reply.status_code in (404, 409) and self.current(job) is False:
            raise Lost("The run lease ended.")
        return reply

    def current(self, job):
        reply = self.gateway.patient(
            "POST",
            f"runs/{job.data['run']}/progress",
            job.data,
            job.stopped.is_set,
            json={},
        )
        return reply.is_success

    def prepare(self, job):
        """Use a fresh folder, or the same one when the tool can continue its session."""
        data = job.data
        home = self.root / "runs" / str(UUID(data["run"]))
        folder, marker = home / "work", home / "base.json"
        desk = data["workspace"]
        base = [desk["id"], desk["revision"]] if desk else None
        if self.repository and not desk:
            return self.prepare_branch(job, home, folder, marker)
        try:
            with storage.opened(marker) as source:
                saved = json.load(source)
        except (OSError, ValueError):
            saved = None
        if (
            SESSION.fullmatch(data["session"] or "")
            and folder.is_dir()
            and saved
            and saved["base"] == base
        ):
            self.add_inputs(job, folder)
            return home, folder, data["session"], saved["files"]
        storage.remove(home)
        home.mkdir(mode=0o700)
        folder.mkdir(mode=0o700)
        files: dict[str, str] = {}
        if desk:
            reply = self.ask(job, "GET", "workspace").raise_for_status()
            files = storage.unpack(io.BytesIO(reply.content), folder)
            base = [desk["id"], int(reply.headers["X-Revision"])]
        storage.private(marker, json.dumps({"base": base, "files": files}))
        self.add_inputs(job, folder)
        return home, folder, None, files

    def prepare_branch(self, job, home, folder, marker):
        """Give the run its own branch and worktree of the owner's repository.

        A folder from an earlier attempt stays, with anything it did not commit.
        """
        data, repository = job.data, self.repository
        write = data["policy"]["access"] == "write"
        branch = branch_of(data["task"], data["run"])
        kept = (folder / ".git").is_file()
        if not kept:
            storage.remove(home)
            home.mkdir(mode=0o700)
        repository.fetch()
        repository.checkout(folder, branch, write)
        data["repository"] = {
            "name": repository.name,
            "branch": branch if write else "",
        }
        storage.private(marker, json.dumps({"base": ["repository"], "files": {}}))
        self.add_inputs(job, folder)
        session = data["session"] or ""
        return (
            home,
            folder,
            session if kept and SESSION.fullmatch(session) else None,
            {},
        )

    def commit(self, job, folder, note):
        """Commit on the run's branch. The answer is empty, or why nothing was committed."""
        held = job.data.get("repository")
        if not held or not held["branch"]:
            return ""
        try:
            self.repository.commit(
                folder,
                held["branch"],
                f"{job.data['task']}: {short(note, 72)}",
                self.gateway.secrets,
            )
        except (GitError, OSError) as error:
            return str(error)
        return ""

    def send_changes(self, job, folder, note):
        """Return commits and a diff. The repository and its credentials stay here."""
        if problem := self.commit(job, folder, note):
            return problem
        held = job.data["repository"]
        if not held["branch"]:
            return ""
        if "repository.changes" not in self.accepts:
            return "the server is too old to take commits"
        try:
            found = self.repository.changes(held["branch"], self.repository.base())
        except GitError as error:
            return str(error)
        if not found:
            return ""
        reply = self.ask(job, "PUT", "changes", json=found)
        return "" if reply.is_success else "refused by the server"

    def add_inputs(self, job, folder):
        # An earlier attempt may have left a link here.
        storage.remove(folder / INPUTS)
        if job.data["inputs"]:
            reply = self.ask(job, "GET", "inputs").raise_for_status()
            storage.unpack(io.BytesIO(reply.content), folder / INPUTS)

    def execute(self, job):
        if job.data["policy"].get("isolated") and not self.container:
            self.give_back(job, "This run needs an isolated worker.", False)
            return
        if reason := self.runtime.refuse(job.data):
            self.give_back(job, reason, False)
            return
        home, folder, session, before = self.prepare(job)
        commands = self.runtime.contained or (
            (self.options.commands or bool(self.container))
            and job.data["policy"]["commands"]
        )
        options = Options(self.options.model, commands, bool(self.container))
        started = time.monotonic()
        try:
            seen = self.launch(job, home, folder, session, options)
        except BaseException:
            self.commit(job, folder, "unfinished work")
            raise
        if job.stopped.is_set() or not seen.report:
            # Keep what an interrupted or failed attempt did on the run's branch.
            self.commit(job, folder, f"unfinished work, attempt {job.data['attempt']}")
        if "usage.requests" not in self.accepts:
            seen.usage.pop("requests", None)  # An older server would refuse the report.
        if self.options.model and seen.usage:
            seen.usage = {"model": self.options.model, **seen.usage}
        self.account(job.data, seen.usage)
        if job.stopped.is_set():
            raise Lost(job.reason)
        elapsed = int((time.monotonic() - started) * 1000)
        if SESSION.fullmatch(seen.session):
            self.ask(job, "POST", "progress", json={"session": seen.session})
        if not seen.report:
            self.give_back(
                job, seen.error or "The tool ended without a report.", seen.retry
            )
            return
        report = {
            **seen.report,
            "summary": seen.report["summary"][:4000],
            "limitations": seen.report["limitations"][:1800],
            "evidence": seen.report["evidence"][:16],
            "findings": [
                {"title": item["title"][:180], "content": item["content"][:4000]}
                for item in seen.report["findings"][:5]
            ],
            "messages": [
                {**item, "to": item["to"] if item["audience"] == "selected" else []}
                for item in (seen.report.get("messages") or [])[:4]
            ],
        }
        if seen.blocked:
            hosts = ", ".join(sorted(seen.blocked)[:5])
            report["limitations"] = short(
                f"{report['limitations']} Blocked network access: {hosts}.", 2000
            )
        if job.data.get("repository"):
            problem = self.send_changes(job, folder, report["summary"])
            missing = {"the code changes": problem} if problem else {}
        else:
            missing = self.deliver(job, home, folder, before)
        if missing:
            report["limitations"] = short(
                f"{report['limitations']} Not returned: {storage.explain(missing)}",
                2000,
            )
        reply = self.ask(
            job,
            "POST",
            "finish",
            json={
                "key": uuid4().hex,
                "report": report,
                "usage": seen.usage,
                "duration_ms": elapsed,
            },
        )
        if not reply.is_success:
            self.give_back(job, "The report was refused by the server.", False)

    def launch(self, job, home, folder, session, options):
        command = self.runtime.command(job.data, folder, session, options)
        if not self.container:
            return self.supervise(job, home, folder, options, command)
        access = job.data["policy"]["access"]
        with isolation.Cell(
            self.container, job.data["run"], self.instance, home, access
        ) as cell:
            seen = self.supervise(job, home, folder, options, cell.command(command))
            seen.blocked = set(cell.proxy.blocked)
        return seen

    def account(self, data, usage):
        """Report what the attempt used, also when it was stopped or failed.

        The file stays until the server has it, so a lost connection loses no usage.
        """
        if not usage:
            return
        path = self.root / "usage" / f"{UUID(data['lease'])}.json"
        kept = {"run": data["run"], "lease": data["lease"], "usage": usage}
        storage.private(path, json.dumps(kept))
        self.send_usage(path, kept)

    def send_usage(self, path, kept):
        with contextlib.suppress(httpx.TransportError, Refused):
            reply = self.gateway.send(
                "POST",
                f"runs/{kept['run']}/usage",
                kept,
                json={"usage": kept["usage"]},
            )
            if reply.status_code < 500:
                path.unlink(missing_ok=True)

    def send_old_usage(self):
        for path in (self.root / "usage").glob("*.json"):
            try:
                with storage.opened(path) as source:
                    self.send_usage(path, json.loads(source.read(65536)))
            except (OSError, ValueError, KeyError, TypeError):
                path.unlink(missing_ok=True)

    def supervise(self, job, home, folder, options, command):
        seen = Execution()
        process = subprocess.Popen(
            command,
            cwd=folder,
            env=self.container.environment()
            if self.container
            else environment(self.extra),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        job.begin(process)
        storage.private(
            home / "process.json",
            json.dumps({"pid": process.pid, "started": started_at(process.pid)}),
        )
        if not job.data.get("limits"):
            job.data["limits"] = {}
        over = threading.Event()
        limit = threading.Thread(
            target=self.watch_time, args=(job, process, seen, over), daemon=True
        )
        limit.start()
        errors: list[bytes] = []
        drain = threading.Thread(target=self.drain, args=(process, errors))
        drain.start()
        ended = threading.Event()
        notes = threading.Thread(target=self.report_progress, args=(job, seen, ended))
        notes.start()
        space = threading.Thread(
            target=self.watch_disk, args=(process, home, seen, ended)
        )
        space.start()
        load = threading.Thread(target=self.watch_load, args=(process, seen, ended))
        load.start()
        try:
            assert process.stdin and process.stdout
            with contextlib.suppress(BrokenPipeError), process.stdin as given:
                given.write(self.runtime.prompt(job.data, options.commands).encode())
            self.read(process, home, seen)
        finally:
            # A finished tool leaves nothing running behind it.
            end_group(process.pid)
            process.wait()
            ended.set()
            over.set()
            drain.join()
            notes.join()
            space.join()
            load.join()
            (home / "process.json").unlink(missing_ok=True)
        self.runtime.conclude(job.data, seen)
        if seen.stopped:
            seen.report, seen.error = None, seen.stopped
        if not seen.report and not seen.error:
            tail = b"".join(errors).decode(errors="replace")[-300:]
            seen.error = short(f"The tool ended with code {process.returncode}. {tail}")
        return seen

    def expire(self, process, seen, reason):
        """End the tool for good. Its report no longer counts."""
        seen.stopped = short(reason)
        seen.retry = False
        end_group(process.pid, self.runtime.grace)

    def watch_time(self, job, process, seen, over):
        """Stop the tool at its time limit. The server can raise the limit meanwhile."""
        start = time.monotonic()
        while not over.wait(1):
            most = min(job.data["limits"].get("seconds") or self.timeout, self.timeout)
            if time.monotonic() - start >= most:
                late = f"The tool did not finish within {most} seconds."
                return self.expire(process, seen, late)

    def watch_disk(self, process, home, seen, ended):
        """Stop a tool that fills the disk. It can pass the limit between two checks."""
        while not ended.wait(DISK_SECONDS):
            if storage.usage(home, self.disk.run) > self.disk.run:
                size = self.disk.run // storage.MIB
                self.expire(
                    process, seen, f"The run used more than {size} MiB of disk space."
                )
                return

    def watch_load(self, process, seen, ended):
        """Stop a tool that takes too much of this computer. A container has real limits."""
        limit = self.load
        if self.container or not (limit.memory or limit.processes):
            return
        while not ended.wait(LOAD_SECONDS):
            used, found = 0, family(process.pid)
            for item in found:
                with contextlib.suppress(psutil.Error):
                    used += item.memory_info().rss
            if limit.memory and used > limit.memory:
                size = limit.memory // storage.MIB
                self.expire(
                    process, seen, f"The run used more than {size} MiB of memory."
                )
                return
            if limit.processes and len(found) > limit.processes:
                self.expire(
                    process, seen, f"The run had more than {limit.processes} processes."
                )
                return

    def read(self, process, home, seen):
        written = 0
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(home / "output.jsonl", flags, 0o600), "ab") as log:
            while line := process.stdout.readline(LINE):
                if written < LOG:
                    written += log.write(line)
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict):
                    self.runtime.read(event, seen)

    def drain(self, process, errors):
        while part := process.stderr.read1(4096):
            errors.append(part)
            del errors[:-4]

    def report_progress(self, job, seen, ended):
        sent = ""
        # The end of the tool wakes this thread, so a short run is not held up.
        while not ended.wait(NOTE_SECONDS):
            if job.stopped.is_set():
                return
            note = seen.note[:500]
            if note == sent:
                continue
            try:
                self.gateway.send(
                    "POST",
                    f"runs/{job.data['run']}/progress",
                    job.data,
                    json={"note": note},
                )
                sent = note
            except (httpx.TransportError, Refused):
                pass  # The heartbeat decides whether the run continues.

    def deliver(self, job, home, folder, before):
        """Return the changed code tree, or the new files of a task without a workspace.

        The answer names what stays on this computer, with the reason.
        """
        code = bool(job.data["workspace"])
        found = storage.collect(
            folder,
            before,
            storage.CODE if code else storage.Limits(),
            [item.encode() for item in self.gateway.secrets],
            (INPUTS,),
        )
        missing = dict(found.skipped)
        if job.data["policy"]["access"] != "write" or (
            found.files == before and not found.stopped
        ):
            return missing
        if code:
            # A tree replaces the whole revision, so an incomplete one would delete files.
            problem = found.lost(before) or self.return_tree(
                job, home, folder, found.files
            )
            return {**missing, "the code changes": problem} if problem else missing
        if found.stopped:
            missing["other files"] = found.stopped
        new = {
            path: digest
            for path, digest in found.files.items()
            if before.get(path) != digest
        }
        task = re.sub(r"[^\w-]", "-", job.data["task"])[:60]
        packed = home / "files.zip"
        sources = {path: folder / path for path in new}
        if len(new) > SINGLE_FILES or any("/" in path for path in new):
            try:
                storage.pack(folder, new, packed)
            except (OSError, ValueError) as error:
                return {**missing, f"{len(new)} files": str(error)}
            sources = {f"{task}-files.zip": packed}
        for name, path in sources.items():
            with storage.opened(path) as source:
                data = source.read(storage.Limits.file + 1)
            if not self.upload(job, name, data) and not self.upload(
                job, f"{task}-{name}"[:150], data
            ):
                missing[name] = "empty or refused by the server"
        packed.unlink(missing_ok=True)
        return missing

    def return_tree(self, job, home, folder, files):
        """Return the whole tree. The answer is empty, or the reason it was not taken."""
        with storage.opened(home / "base.json") as source:
            base, _ = json.load(source).values()
        packed = home / "tree.zip"
        try:
            content = storage.pack(folder, files, packed, storage.CODE).read_bytes()
        except (OSError, ValueError) as error:
            return str(error)
        finally:
            packed.unlink(missing_ok=True)
        reply = self.ask(
            job,
            "PUT",
            "workspace",
            content=content,
            headers={"X-Base": str(base[1])},
        )
        if not reply.is_success:
            detail = reply.json().get("detail", "") if reply.content else ""
            return short(detail or "refused by the server", 200)
        base[1] = reply.json()["revision"]
        storage.private(home / "base.json", json.dumps({"base": base, "files": files}))
        return ""

    def upload(self, job, name, data):
        if not data or len(data) > storage.Limits.file:
            return False
        return self.ask(
            job, "PUT", "artifacts", content=data, headers={"X-Filename": quote(name)}
        ).is_success


def started_at(pid):
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return 0


def credential(path):
    if path:
        return storage.credential_file(Path(path).expanduser())
    return os.environ.pop("MESH_WORKER_TOKEN", "").strip()


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=sorted(RUNTIMES))
    parser.add_argument("--root", help="folder for this agent's runs")
    parser.add_argument("--url", default=os.getenv("MESH_URL", "http://127.0.0.1:8787"))
    parser.add_argument("--token-file", help="private file with the worker credential")
    parser.add_argument("--binary", default="", help="path of the tool")
    parser.add_argument("--model", default="", help="model name for the tool")
    parser.add_argument("--slots", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--timeout", type=int, default=1800, help="seconds for one run")
    parser.add_argument(
        "--max-run-mb", type=int, default=2048, help="disk space for one run"
    )
    parser.add_argument(
        "--max-total-mb", type=int, default=10240, help="disk space for the folder"
    )
    parser.add_argument(
        "--keep-days", type=float, default=14, help="days to keep finished runs"
    )
    parser.add_argument("--pass-env", action="append", default=[], metavar="NAME")
    parser.add_argument(
        "--allow-commands",
        action="store_true",
        help="let runs that allow it execute commands on this computer",
    )
    parser.add_argument(
        "--isolate",
        choices=isolation.ENGINES,
        help="run the tool in a container that sees only its own run",
    )
    parser.add_argument("--image", default="", help="sha256 digest of the tool's image")
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="one more host that isolated runs may reach",
    )
    parser.add_argument(
        "--memory-mb",
        type=int,
        help="memory for one run (4096 in a container and for an ACP agent)",
    )
    parser.add_argument("--cpus", type=float, default=2)
    parser.add_argument(
        "--processes",
        type=int,
        help="processes for one run (512 in a container and for an ACP agent)",
    )
    parser.add_argument(
        "--repo",
        default="",
        metavar="URL_OR_FOLDER",
        help="Git repository to work on; each task gets its own branch",
    )
    parser.add_argument(
        "--base", default="", help="branch that tasks start from (the default branch)"
    )
    parser.add_argument(
        "--pull-requests",
        action="store_true",
        help="after a person accepts a task, push its branch and open a draft pull request",
    )
    parser.add_argument(
        "--github-repo", default="", help="owner/name, if --repo does not say it"
    )
    parser.add_argument("--github-api", default="https://api.github.com")
    parser.add_argument("--agent-url", default="", help="address of an A2A agent")
    parser.add_argument("--a2a-version", choices=["1.0", "0.3"], default="1.0")
    parser.add_argument(
        "--agent-token-env",
        default="",
        metavar="NAME",
        help="variable that holds the A2A agent's bearer token",
    )
    parser.add_argument(
        "--agent-command", default="", help="command that starts an ACP agent"
    )
    parser.add_argument("--once", action="store_true", help="stop after one run")
    parser.add_argument("--check", action="store_true", help="only inspect the tool")
    chosen = parser.parse_args(arguments)
    # Everything the worker and its tool create stays private to this user.
    os.umask(0o077)
    try:
        if "MESH_WORKER_TOKEN" in chosen.pass_env:
            parser.error("The tool never receives the worker credential.")
        kind = RUNTIMES[chosen.runtime]
        if chosen.isolate or chosen.runtime == "acp":
            chosen.memory_mb = chosen.memory_mb or 4096
            chosen.processes = chosen.processes or 512
        container = None
        if chosen.isolate:
            if chosen.binary:
                parser.error("An isolated run uses the tool inside the image.")
            container = isolation.Container.configure(
                chosen.isolate,
                chosen.image,
                hosts=frozenset({*kind.hosts, *chosen.allow_host}),
                secrets=tuple(chosen.pass_env),
                memory=chosen.memory_mb,
                cpus=chosen.cpus,
                processes=chosen.processes,
            )
        elif chosen.image or chosen.allow_host:
            parser.error("--image and --allow-host need --isolate.")
        runtime = kind(chosen.binary, container)
        runtime.configure(chosen)
        ready = runtime.ready()
        print(
            f"{runtime.name} {runtime.version()} at {runtime.binary}, "
            + ("signed in." if ready else "not signed in.")
            + (
                f" Name one of {' or '.join(runtime.keys)} with --pass-env."
                if container and not ready
                else ""
            ),
            file=sys.stderr,
        )
        if chosen.check or not ready:
            return 0 if ready else 1
        token = credential(chosen.token_file)
        if not token or not chosen.root:
            parser.error("Give --root and a credential in MESH_WORKER_TOKEN or a file.")
        github = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
        secrets = [github, *(os.environ.get(name, "") for name in chosen.pass_env)]
        repository = None
        if chosen.repo:
            repository = Repository(
                chosen.repo,
                Path(chosen.root).expanduser(),
                chosen.base,
                chosen.pull_requests,
            )
            if repository.uncommitted():
                print(
                    "Your folder has uncommitted changes. Tasks do not see them and "
                    "leave your folder as it is.",
                    file=sys.stderr,
                )
        pulls = None
        if chosen.pull_requests:
            if not repository:
                parser.error("--pull-requests needs --repo.")
            pulls = Pulls(
                repository,
                github,
                chosen.github_api,
                chosen.github_repo,
            )
        worker = Worker(
            Gateway(
                httpx.Client(base_url=address(chosen.url), timeout=60), token, secrets
            ),
            runtime,
            Path(chosen.root).expanduser(),
            Options(chosen.model, chosen.allow_commands),
            slots=chosen.slots,
            timeout=chosen.timeout,
            extra=chosen.pass_env,
            disk=Disk(
                chosen.max_run_mb * storage.MIB,
                chosen.max_total_mb * storage.MIB,
                chosen.keep_days,
            ),
            load=Load((chosen.memory_mb or 0) * storage.MIB, chosen.processes or 0),
            repository=repository,
            pulls=pulls,
        )
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    signal.signal(signal.SIGTERM, lambda *_: worker.stop("The worker was stopped."))
    failure = worker.run(chosen.once)
    if failure:
        print(failure, file=sys.stderr)
    return 1 if failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
