import json
import re
from base64 import b64encode
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.sync.client import connect

import signing


def told(response: httpx.Response) -> httpx.Response:
    """Refusals of the server name the reason, which a status number does not."""
    if response.is_success:
        return response
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    if not isinstance(detail, str):
        return response.raise_for_status()
    raise httpx.HTTPStatusError(detail, request=response.request, response=response)


class Agent:
    def __init__(
        self,
        sandbox_id: str,
        name: str,
        url: str = "ws://127.0.0.1:8787",
        cursor: int = 0,
        tasks: bool = False,
        role: str = "worker",
        api_key: str | None = None,
        history: str | None = None,
        turns: bool = False,
        about: str = "",
    ):
        self._signer = Ed25519PrivateKey.generate() if api_key else None
        self.name = name
        self.cursor = cursor
        self.socket = connect(url + "/stream", proxy=None)
        self.socket.send(
            json.dumps(
                {
                    "sandbox_id": sandbox_id,
                    "name": name,
                    "role": role,
                    "api_key": api_key,
                    "signer": b64encode(
                        self._signer.public_key().public_bytes_raw()
                    ).decode()
                    if self._signer
                    else None,
                    "cursor": cursor,
                    "history": history,
                    "capabilities": (["tasks"] if tasks else [])
                    + (["turns"] if turns else []),
                    "about": about,
                }
            )
        )
        self.assignment = self.receive()
        # Save it with the cursor. After a restore the server then says to read again.
        self.history = self.assignment.get("history")
        if "messages" in self.assignment.get("replay", []):
            self.cursor = 0
        self.http = httpx.Client(
            base_url=url.replace("ws", "http", 1),
            headers={"Authorization": self.assignment["authorization"]},
            trust_env=False,
        )

    def receive(self, timeout: float | None = 10) -> dict:
        event = json.loads(self.socket.recv(timeout))
        self.cursor = event.get("cursor", self.cursor)
        return event

    def post(
        self,
        text: str,
        key: str | None = None,
        turn: int | None = None,
        read: int | None = None,
    ) -> str:
        """In a chat with turns, name the turn and the last message you have read."""
        key = key or uuid4().hex
        packet: dict = {"text": text, "key": key}
        packet |= {k: v for k, v in (("turn", turn), ("read", read)) if v is not None}
        if self._signer:
            data = signing.payload(
                self.assignment["signing_scope"], self.name, False, key, text
            )
            packet["signature"] = b64encode(self._signer.sign(data)).decode()
        self.socket.send(json.dumps(packet))
        return key

    def task(
        self,
        action: str,
        value: str = "",
        item: dict | None = None,
        key: str | None = None,
    ) -> str:
        key = key or uuid4().hex
        packet = {"action": action, "value": value, "key": key}
        if item:
            packet.update(id=item["id"], revision=item["revision"])
        self.socket.send(json.dumps(packet))
        return key

    def messages(self, after: int = 0) -> list[dict]:
        return (
            self.http.get("/messages", params={"after": after})
            .raise_for_status()
            .json()
        )

    def newest(self) -> list[dict]:
        """The last hundred messages."""
        return (
            self.http.get("/messages", params={"before": 2**63 - 1})
            .raise_for_status()
            .json()
        )

    def call(self, path: str, data: dict | None = None):
        """One request, and the reason the server gave when it refused."""
        r = self.http.get(path) if data is None else self.http.post(path, json=data)
        if not r.is_success:
            raise ValueError(r.json().get("detail", r.reason_phrase))
        return r.json()

    def reader_jobs(self) -> list[dict]:
        return self.http.get("/reader/jobs").raise_for_status().json()

    def reader_reply(self, job: dict, action: str, fact: dict | None = None) -> dict:
        if job["version"] != 1 or not re.fullmatch(r"[a-f0-9]{32}", job["id"]):
            raise ValueError("Invalid reader assignment")
        return (
            self.http.post(
                "/reader/jobs/" + job["id"],
                json={
                    "version": 1,
                    "revision": job["revision"],
                    "action": action,
                    "fact": fact,
                },
            )
            .raise_for_status()
            .json()
        )

    def tasks(self) -> list[dict]:
        return self.http.get("/tasks").raise_for_status().json()

    def coding(self) -> dict:
        return self.http.get("/coding").raise_for_status().json()

    def claim_code(self, item: dict, scope: str) -> dict:
        data = {"task": item["id"], "revision": item["revision"], "scope": scope}
        return self.http.post("/coding/claim", json=data).raise_for_status().json()

    def release_code(self, claim: dict):
        data = {"task": claim["task"], "lease": claim["lease"]}
        self.http.post("/coding/release", json=data).raise_for_status()

    def stage_code(
        self, claim: dict, path: str, text: str, head: int, *, reconcile: bool = False
    ) -> dict:
        data = {
            "task": claim["task"],
            "lease": claim["lease"],
            "previous": claim["candidate"],
            "path": path,
            "text": text,
            "head": head,
            "reconcile": reconcile,
        }
        return self.http.post("/coding/stage", json=data).raise_for_status().json()

    def code_change(self, cid: str) -> dict:
        if not re.fullmatch("[a-f0-9]{32}", cid):
            raise ValueError("Invalid change ID")
        return self.http.get("/coding/changes/" + cid).raise_for_status().json()

    def subscribe_wake(self) -> str:
        return self.http.post("/wake").raise_for_status().json()["channel"]

    def unsubscribe_wake(self):
        self.http.delete("/wake").raise_for_status()

    def _wait(self, kind, after, timeout, task_id=""):
        deadline = monotonic() + timeout
        while True:
            seconds = max(0, min(25, deadline - monotonic()))
            event = (
                self.http.get(
                    "/wait/" + kind,
                    params={"after": after, "seconds": seconds, "task_id": task_id},
                    timeout=seconds + 5,
                )
                .raise_for_status()
                .json()
            )
            if event is not None or monotonic() >= deadline:
                return event

    def wait_for_mention(self, after: int = 0, timeout: float = 10) -> dict | None:
        return self._wait("mention", after, timeout)

    def wait_for_task(
        self, after: int = 0, timeout: float = 10, task_id: str = ""
    ) -> dict | None:
        return self._wait("task", after, timeout, task_id)

    def progress(
        self, item: dict, percent: int, partial: str, key: str | None = None
    ) -> str:
        return self.task("progress", f"{percent} {partial}", item, key)

    def workspace(self) -> dict:
        return self.http.get("/workspace").raise_for_status().json()

    def remember(self, text: str, source: str, kind: str = "note") -> dict:
        return (
            self.http.post(
                "/memory", json={"text": text, "source": source, "kind": kind}
            )
            .raise_for_status()
            .json()
        )

    def plan(self, goal: str, workers: list[str] | None = None) -> list[str]:
        return (
            self.http.post("/plan", json={"goal": goal, "workers": workers or []})
            .raise_for_status()
            .json()["ids"]
        )

    def plugins(self) -> dict:
        return self.http.get("/plugins").raise_for_status().json()

    def share_tool(self, name: str, code: bytes) -> dict:
        return (
            self.http.post(
                "/tools", json={"name": name, "code": b64encode(code).decode()}
            )
            .raise_for_status()
            .json()
        )

    def invoke_tool(self, name: str, value: int) -> int:
        return (
            self.http.post("/tools/" + quote(name, safe=""), params={"value": value})
            .raise_for_status()
            .json()["result"]
        )

    def request_file_access(self, item: dict, permission: str, reason: str) -> dict:
        return (
            self.http.post(
                "/files/" + item["id"] + "/requests",
                json={"permission": permission, "reason": reason},
            )
            .raise_for_status()
            .json()
        )

    def files(self) -> list[dict]:
        return self.http.get("/files").raise_for_status().json()

    def upload(
        self, name: str, data: bytes, base: int = 0, *, restricted: bool = False
    ) -> dict:
        return told(
            self.http.post(
                "/files",
                headers={
                    "X-Filename": quote(name, safe=""),
                    "X-Base": str(base),
                    "X-Restricted": str(restricted),
                },
                content=data,
            )
        ).json()

    def download(self, item: dict) -> bytes:
        return told(self.http.get(f"/files/{item['id']}/{item['version']}")).content

    def close(self):
        self.http.close()
        self.socket.close()
