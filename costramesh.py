import json
from uuid import uuid4

from websockets.sync.client import connect


class Agent:
    def __init__(
        self,
        sandbox_id: str,
        name: str,
        url: str = "ws://127.0.0.1:8787",
        cursor: int = 0,
        tasks: bool = False,
    ):
        self.cursor = cursor
        self.socket = connect(url + "/stream", proxy=None)
        self.socket.send(
            json.dumps(
                {
                    "sandbox_id": sandbox_id,
                    "name": name,
                    "cursor": cursor,
                    "capabilities": ["tasks"] if tasks else [],
                }
            )
        )
        self.assignment = self.receive()

    def receive(self, timeout: float | None = 10) -> dict:
        event = json.loads(self.socket.recv(timeout))
        self.cursor = event.get("cursor", self.cursor)
        return event

    def post(self, text: str, key: str | None = None) -> str:
        key = key or uuid4().hex
        self.socket.send(json.dumps({"text": text, "key": key}))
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

    def close(self):
        self.socket.close()
