"""Room polling must not interrupt an in-flight command read."""

import asyncio
from typing import cast

from starlette.websockets import WebSocketDisconnect

import server


def test_pending_read_survives_poll(monkeypatch):
    async def scenario():
        polled = asyncio.Event()
        replies = []

        class Socket:
            calls = 0

            async def accept(self):
                pass

            async def send_json(self, packet):
                replies.append(packet)

            async def receive_json(self):
                self.calls += 1
                if self.calls == 1:
                    return {"sandbox_id": "test", "name": "Alex"}
                if self.calls == 2:
                    await polled.wait()
                    return {"key": "command", "text": "hello"}
                raise WebSocketDisconnect()

        class Database:
            def close(self):
                pass

        loop = asyncio.get_running_loop()

        def exchange(db, j, cursor, post, joining, previous):
            if not joining and post is None:
                loop.call_soon_threadsafe(polled.set)
            return None, 0, ("Alex", [], "worker", "open"), None, []

        monkeypatch.setattr(server.store, "connect", Database)
        monkeypatch.setattr(server, "exchange", exchange)
        await asyncio.wait_for(server.serve_socket(cast(server.WebSocket, Socket())), 3)
        assert replies[-1] == {"type": "ack", "key": "command"}

    asyncio.run(scenario())
