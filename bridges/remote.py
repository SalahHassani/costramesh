"""Speak to an agent that has its own protocol, for one run of a CostraMesh worker.

The worker starts this file as its tool. It reads the task on its input and prints one
JSON event per line. It stands alone, so nothing in a run's folder can replace a module.

A2A reaches an agent on another system over HTTPS. ACP starts an agent on this computer."""

import argparse
import base64
import contextlib
import ipaddress
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

MIB = 1024 * 1024
MAX_REPLY = 16 * MIB
MAX_FILE = 5 * MIB
MAX_FILES = 40
MAX_TEXT = 200_000
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,96}")


class Failure(Exception):
    def __init__(self, reason, retry=False):
        super().__init__(reason)
        self.retry = retry


def tell(kind, **values):
    print(json.dumps({"type": kind, **values}), flush=True)


def shape(value):
    """What the other side sent, if it is an object. Anything else counts as empty."""
    return value if isinstance(value, dict) else {}


def names(values, limit=10):
    """Short names without commas, because they travel as one line."""
    found = [value for value in values or [] if isinstance(value, str)]
    clean = [
        " ".join(re.sub(r"[^\w ./*+-]+", " ", value).split())[:60] for value in found
    ]
    return [value for value in dict.fromkeys(clean) if value][:limit]


def check_address(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if parts.username or parts.password or not host:
        raise Failure("Give the agent's address without a name or password in it.")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise Failure("Use https for an agent on another computer.")
    return url


class A2A:
    """A client for the JSON-RPC binding of A2A 1.0, and of 0.3 for older agents."""

    NAMES: ClassVar = {
        "1.0": ("SendMessage", "GetTask", "CancelTask"),
        "0.3": ("message/send", "tasks/get", "tasks/cancel"),
    }
    WAITING = ("submitted", "working", "unspecified", "unknown", "")

    def __init__(self, url, version, token="", most=0):
        self.requests, self.most = 0, most
        self.url, self.protocol = check_address(url), version
        headers = {"A2A-Version": version} if version != "0.3" else {}
        if token:
            headers["Authorization"] = "Bearer " + token
        # A redirect could carry the token to another host, so none is followed.
        self.http = httpx.Client(timeout=60, headers=headers, follow_redirects=False)
        self.task = ""

    def fetch(self, method, url, **values):
        with self.http.stream(method, url, **values) as reply:
            data = bytearray()
            for part in reply.iter_bytes():
                data += part
                if len(data) > MAX_REPLY:
                    raise Failure("The remote agent sent more than 16 MiB.")
            return reply.status_code, bytes(data)

    def call(self, operation, params):
        # Telling the other side to stop is always allowed.
        if self.most and self.requests >= self.most and operation != 2:
            self.leave()
            raise Failure(f"The run may send only {self.most} requests.")
        self.requests += 1
        method = self.NAMES[self.protocol][operation]
        body = {"jsonrpc": "2.0", "id": uuid4().hex, "method": method, "params": params}
        status, data = self.fetch("POST", self.url, json=body)
        if status in (401, 403):
            raise Failure("The remote agent refused the credential.")
        if status in (429, 502, 503, 504):
            raise httpx.TransportError(f"The remote agent answered {status}.")
        try:
            reply = json.loads(data)
        except (ValueError, RecursionError):
            reply = None
        if not isinstance(reply, dict):
            raise Failure(f"The remote agent gave no usable answer ({status}).")
        if reply.get("error"):
            detail = reply["error"]
            text = detail.get("message") if isinstance(detail, dict) else detail
            raise Failure(f"The remote agent refused: {str(text)[:200]}")
        if reply.get("id") != body["id"] or not isinstance(reply.get("result"), dict):
            raise Failure("The remote agent answered another request.")
        return reply["result"]

    def card(self):
        parts = urlsplit(self.url)
        address = f"{parts.scheme}://{parts.netloc}/.well-known/agent-card.json"
        status, data = self.fetch("GET", address)
        try:
            found = json.loads(data) if status == 200 else {}
        except (ValueError, RecursionError):
            found = {}
        return shape(found)

    def discover(self):
        """What the agent says of itself, and whether this client can speak to it."""
        card = self.card()
        spoken = [
            (str(item.get("protocolBinding")), str(item.get("protocolVersion")))
            for item in map(shape, card.get("supportedInterfaces") or [])
        ]
        if not spoken and card.get("protocolVersion"):
            # Before 1.0 the card had one main transport and a list of others.
            others = map(shape, card.get("additionalInterfaces") or [])
            spoken = [
                (str(name or "JSONRPC"), str(card["protocolVersion"]))
                for name in (
                    card.get("preferredTransport"),
                    *(item.get("transport") for item in others),
                )
            ]
        if spoken and not any(
            binding.upper() == "JSONRPC"
            and (version + ".").startswith(self.protocol + ".")
            for binding, version in spoken
        ):
            offered = ", ".join(sorted({f"{one} {two}" for one, two in spoken}))
            raise Failure(
                f"The agent offers {offered[:200]}, and not JSONRPC {self.protocol}."
            )
        inputs = names(card.get("defaultInputModes"))
        if inputs and not any(
            item in ("text", "*/*") or item.startswith("text/") for item in inputs
        ):
            raise Failure("The agent takes no text.")
        return {
            "name": str(card.get("name") or "")[:80],
            "version": str(card.get("version") or "")[:80],
            "inputs": ["text/plain"],
            "outputs": names(card.get("defaultOutputModes")),
            "skills": names(
                shape(item).get("name") for item in card.get("skills") or []
            ),
        }

    def send(self, text, session):
        message: dict[str, Any] = {"messageId": uuid4().hex}
        if self.protocol == "0.3":
            message |= {
                "kind": "message",
                "role": "user",
                "parts": [{"kind": "text", "text": text}],
            }
            settings = {"blocking": False}
        else:
            message |= {"role": "ROLE_USER", "parts": [{"text": text}]}
            settings = {"returnImmediately": True}
        # An open question belongs to its task. A finished task only shares its context.
        if session.startswith("t-"):
            message["taskId"] = session[2:]
        elif session.startswith("c-"):
            message["contextId"] = session[2:]
        # Not repeated after a lost connection, because the work could start twice.
        result = self.call(0, {"message": message, "configuration": settings})
        if self.protocol == "0.3":
            return result if result.get("kind") == "task" else {"message": result}
        return result.get("task") or {"message": result.get("message") or {}}

    def state(self, task):
        status = task.get("status")
        value = str(status.get("state", "") if isinstance(status, dict) else "")
        return value.removeprefix("TASK_STATE_").lower().replace("_", "-")

    def follow(self, task):
        """Ask for the task until it needs somebody or has ended."""
        self.task = str(task.get("id", ""))
        if not self.task:
            raise Failure("The remote agent named no task.")
        delay, lost, last = 1.0, 0, ""
        while self.state(task) in self.WAITING:
            note = self.text(self.parts_of_status(task))[:300]
            if note and note != last:
                tell("note", text=note)
                last = note
            time.sleep(delay)
            delay = min(delay * 1.5, 15)
            try:
                task = self.call(1, {"id": self.task})
                lost = 0
            except httpx.TransportError as error:
                lost += 1
                if lost > 10:
                    raise Failure(
                        f"The remote agent was lost. {error}", True
                    ) from error
        return task

    @staticmethod
    def parts_of_status(task):
        status = task.get("status")
        message = status.get("message") if isinstance(status, dict) else None
        return message.get("parts") or [] if isinstance(message, dict) else []

    @staticmethod
    def text(parts):
        return "\n".join(
            str(part["text"])
            for part in parts
            if isinstance(part, dict) and part.get("text")
        )[:MAX_TEXT]

    def files(self, parts, folder, left_out):
        """Save files that the agent sent. Links are named and never opened."""
        for part in parts:
            if not isinstance(part, dict) or part.get("text"):
                continue
            inner: Any = (
                part.get("file") if isinstance(part.get("file"), dict) else part
            )
            name = str(inner.get("filename") or inner.get("name") or "result")
            data = inner.get("raw") or inner.get("bytes")
            if part.get("data") is not None:
                content = json.dumps(part["data"], indent=1).encode()
                name = name if "." in name else name + ".json"
            elif isinstance(data, str):
                try:
                    content = (
                        base64.b64decode(data + "=" * (-len(data) % 4), "-_")
                        if ("-" in data or "_" in data)
                        else base64.b64decode(data, validate=True)
                    )
                except ValueError:
                    left_out.append(f"{name} (damaged)")
                    continue
            else:
                left_out.append(f"{name} (only a link)")
                continue
            name = re.sub(r"[^\w.-]+", "-", name.replace("\\", "/").split("/")[-1])
            name = name.lstrip(".-")[:100] or "result"
            if len(content) > MAX_FILE or self.saved >= MAX_FILES:
                left_out.append(f"{name} (too large or too many)")
                continue
            path, number = folder / name, 1
            while path.exists() or path.is_symlink():
                number += 1
                path = folder / f"{number}-{name}"
            path.write_bytes(content)
            self.saved += 1

    def cancel(self, *_):
        self.leave()
        tell("spent", requests=self.requests)
        raise SystemExit(1)

    def leave(self):
        """Tell the other side to stop as well. It decides whether it does."""
        if self.task:
            try:
                self.http.timeout = httpx.Timeout(3)
                self.call(2, {"id": self.task})
            except (Failure, httpx.HTTPError):
                pass

    def run(self, text, session, folder):
        self.saved = 0
        signal.signal(signal.SIGTERM, self.cancel)
        try:
            task = self.send(text, session)
        except httpx.TransportError as error:
            raise Failure(f"The remote agent could not be reached. {error}") from error
        left_out: list[str] = []
        if "message" in task:
            message = task["message"] or {}
            parts = message.get("parts") or []
            self.files(parts, folder, left_out)
            context = str(message.get("contextId") or "")
            tell(
                "final",
                text=self.text(parts),
                left_out=left_out[:10],
                session=mark("c", context),
            )
            return
        tell("note", text="The remote agent has the task.")
        task = self.follow(task)
        state = self.state(task)
        said = self.text(self.parts_of_status(task))
        if state == "input-required":
            question = said or "The remote agent needs an answer."
            tell(
                "final", text=question, outcome="question", session=mark("t", self.task)
            )
            return
        if state != "completed":
            reason = {
                "auth-required": "The remote agent needs a sign-in that only its operator can give.",
                "rejected": "The remote agent declined the task.",
                "canceled": "The remote agent cancelled the task.",
            }.get(state, "The remote agent failed.")
            tell("final", text=f"{reason} {said}".strip(), outcome="blocked")
            return
        results = [
            part
            for item in task.get("artifacts") or []
            if isinstance(item, dict)
            for part in item.get("parts") or []
        ]
        self.files(results, folder, left_out)
        answer = "\n\n".join(filter(None, [said, self.text(results)]))
        tell(
            "final",
            text=answer,
            left_out=left_out[:10],
            session=mark("c", str(task.get("contextId") or "")),
        )


def mark(kind, name):
    """Only a name that is safe as an argument can be used again."""
    return f"{kind}-{name}" if SAFE.fullmatch(name) else ""


class ACP:
    """A client for ACP version 1. The agent runs here, with this user's rights.

    It asks before it acts only if it was made to. The answers below follow the run's
    limits, but they cannot hold back an agent that does not ask."""

    READING = ("read", "search", "think")
    WRITING = ("edit", "delete", "move")
    PATIENCE = 3

    def __init__(self, command, folder, write, commands):
        self.folder, self.write, self.commands = folder.resolve(), write, commands
        self.number, self.said, self.listening = 0, "", False
        self.lock = threading.RLock()
        self.prompting, self.stopping = "", False
        self.process = subprocess.Popen(
            command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )

    def write_line(self, body):
        assert self.process.stdin
        line = json.dumps({"jsonrpc": "2.0", **body}) + "\n"
        try:
            with self.lock:
                self.process.stdin.write(line.encode())
                self.process.stdin.flush()
        except BrokenPipeError as error:
            raise Failure("The agent ended early.", True) from error

    def call(self, method, params):
        """Send a request, and serve what the agent asks until its answer comes."""
        assert self.process.stdout
        self.number += 1
        number = self.number
        self.write_line({"id": number, "method": method, "params": params})
        while line := self.process.stdout.readline(MAX_REPLY):
            try:
                item = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(item, dict):
                continue
            if "method" in item:
                self.serve(item)
            elif item.get("id") == number:
                if error := item.get("error"):
                    code = error.get("code") if isinstance(error, dict) else None
                    text = error.get("message") if isinstance(error, dict) else error
                    if code == -32000:
                        raise Failure("The agent is not signed in.")
                    raise Failure(f"The agent refused {method}: {str(text)[:200]}")
                return shape(item.get("result"))
        raise Failure("The agent ended without an answer.", True)

    def cancel(self, *_):
        """Tell the agent first. It has a few seconds to end its turn by itself."""
        if self.stopping or not self.prompting:
            raise SystemExit(1)
        self.stopping = True
        signal.signal(signal.SIGALRM, self.cancel)
        signal.alarm(self.PATIENCE)
        with contextlib.suppress(Failure):
            self.write_line(
                {"method": "session/cancel", "params": {"sessionId": self.prompting}}
            )

    def serve(self, item):
        params = shape(item.get("params"))
        if "id" not in item:
            if item["method"] == "session/update":
                self.update(shape(params.get("update")))
            return
        try:
            if item["method"] == "session/request_permission":
                result = {"outcome": self.permit(params)}
            elif item["method"] == "fs/read_text_file":
                result = {"content": self.read_file(params)}
            elif item["method"] == "fs/write_text_file":
                self.write_file(params)
                result = {}
            else:
                error = {"code": -32601, "message": "Not available here."}
                self.write_line({"id": item["id"], "error": error})
                return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            reason = {"code": -32602, "message": str(error)[:200]}
            self.write_line({"id": item["id"], "error": reason})
            return
        self.write_line({"id": item["id"], "result": result})

    def update(self, item):
        if not self.listening:
            return  # A loaded session repeats what was said before.
        kind = item.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = shape(item.get("content"))
            if content.get("type") == "text":
                self.said = (self.said + str(content.get("text", "")))[-MAX_TEXT:]
        elif kind == "tool_call":
            # The report is what the agent says after its last action.
            if self.said.strip():
                tell("note", text=self.said.strip()[-300:])
            self.said = ""
            if title := item.get("title"):
                tell("note", text=str(title)[:300])

    def inside(self, path):
        found = Path(str(path))
        if not found.is_absolute():
            raise ValueError("Give an absolute path.")
        found = found.resolve()
        if not found.is_relative_to(self.folder):
            raise ValueError("That path is outside the run's folder.")
        return found

    def allowed(self, call):
        if self.stopping:
            return False
        kind = call.get("kind") or "other"
        try:
            places = [self.inside(item["path"]) for item in call.get("locations") or []]
        except (ValueError, KeyError, TypeError):
            return False
        if kind in self.READING:
            return True
        if kind in self.WRITING:
            return self.write and bool(places)
        return kind == "execute" and self.commands

    def permit(self, params):
        if self.stopping:
            return {"outcome": "cancelled"}
        wanted = (
            "allow_once" if self.allowed(params.get("toolCall") or {}) else "reject"
        )
        for option in params.get("options") or []:
            # Never an answer that also counts for later.
            if option.get("kind") in (wanted, wanted + "_once"):
                return {"outcome": "selected", "optionId": option["optionId"]}
        return {"outcome": "cancelled"}

    def read_file(self, params):
        path = self.inside(params["path"])
        if path.stat().st_size > MAX_FILE:
            raise ValueError("The file is too large.")
        text = path.read_text()
        if params.get("line") or params.get("limit"):
            start = max(int(params.get("line") or 1) - 1, 0)
            lines = text.splitlines(keepends=True)[start:]
            text = "".join(lines[: params["limit"]] if params.get("limit") else lines)
        return text

    def write_file(self, params):
        if not self.write:
            raise ValueError("This run may not change files.")
        path, content = self.inside(params["path"]), str(params["content"])
        if len(content) > MAX_FILE:
            raise ValueError("The file is too large.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def start(self):
        found = self.call(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": True, "writeTextFile": self.write},
                    "terminal": False,
                },
                "clientInfo": {"name": "costramesh-worker", "version": "1"},
            },
        )
        if found.get("protocolVersion") != 1:
            raise Failure("The agent speaks another version of ACP.")
        return found

    def run(self, text, session):
        signal.signal(signal.SIGTERM, self.cancel)
        able = shape(self.start().get("agentCapabilities"))
        place = {"cwd": str(self.folder), "mcpServers": []}
        name = session
        if session and able.get("loadSession"):
            self.call("session/load", {"sessionId": session, **place})
        else:
            name = str(self.call("session/new", place).get("sessionId") or "")
        self.listening, self.prompting = True, name
        prompt = [{"type": "text", "text": text}]
        result = self.call("session/prompt", {"sessionId": name, "prompt": prompt})
        reason = result.get("stopReason")
        if reason != "end_turn":
            raise Failure(f"The agent stopped early ({reason}).", reason == "cancelled")
        keep = name if able.get("loadSession") and SAFE.fullmatch(name) else ""
        tell("final", text=self.said.strip(), session=keep)

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("protocol", choices=["a2a", "acp"])
    parser.add_argument("--url", default="")
    parser.add_argument("--version", choices=sorted(A2A.NAMES), default="1.0")
    parser.add_argument("--token-env", default="")
    parser.add_argument("--max-requests", type=int, default=0)
    parser.add_argument("--session", default="")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--commands", action="store_true")
    parser.add_argument("--probe", action="store_true")
    given = list(sys.argv[1:] if arguments is None else arguments)
    # What follows belongs to the agent, whatever it looks like.
    end = given.index("--") if "--" in given else len(given)
    command = given[end + 1 :]
    chosen = parser.parse_args(given[:end])
    agent = None
    try:
        if chosen.protocol == "a2a":
            token = os.environ.get(chosen.token_env, "") if chosen.token_env else ""
            remote = A2A(chosen.url, chosen.version, token, chosen.max_requests)
            if chosen.probe:
                tell("found", **remote.discover())
            else:
                try:
                    remote.run(sys.stdin.read(), chosen.session, Path.cwd())
                finally:
                    if remote.requests:
                        tell("spent", requests=remote.requests)
            return 0
        agent = ACP(command, Path.cwd(), chosen.write, chosen.commands)
        if chosen.probe:
            info = shape(agent.start().get("agentInfo"))
            tell(
                "found",
                name=str(info.get("name") or "")[:80],
                version=str(info.get("version") or "")[:80],
            )
        else:
            agent.run(sys.stdin.read(), chosen.session)
    except Failure as error:
        tell("error", text=str(error), retry=error.retry)
        return 1
    except (httpx.HTTPError, OSError) as error:
        tell("error", text=f"The agent could not be reached. {error}", retry=True)
        return 1
    except (AttributeError, KeyError, TypeError, ValueError):
        # Repeating the request would bring the same answer.
        tell("error", text="The agent's answer did not follow its protocol.")
        return 1
    finally:
        if agent:
            agent.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
