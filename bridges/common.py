"""One local adapter per room. History is read explicitly through HTTP."""

import os
from threading import Lock

from costramesh import Agent


class Connection:
    def __init__(self, name):
        self.agent = Agent(
            os.environ["SANDBOX_ID"],
            name,
            url=os.getenv("MESH_URL", "ws://127.0.0.1:8787"),
            cursor=2**63 - 1,
            tasks=True,
            api_key=os.getenv("MESH_API_KEY"),
        )
        self.lock = Lock()

    def send(self, *, text=None, action=None, value="", item=None, key=None):
        with self.lock:
            agent = self.agent
            nonce = (
                agent.post(text, key)
                if text is not None
                else agent.task(action, value, item, key)
            )
            while True:
                event = agent.receive()
                if event.get("key") == nonce:
                    if event["type"] == "error":
                        raise ValueError(event["message"])
                    return event
