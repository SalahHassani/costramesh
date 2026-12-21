"""One real loopback webhook, a failed delivery and an offline worker."""

import hmac
import json
import secrets
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread

from costramesh import Agent
from examples.federation import Site, free_port


def demo():
    secret = secrets.token_hex(32)
    signals: Queue[dict] = Queue()
    attempts: list[str] = []

    class Listener(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            signature = hmac.digest(secret.encode(), raw, "sha256").hex()
            if self.path != "/wake" or not hmac.compare_digest(
                self.headers.get("X-Mesh-Wake", ""), signature
            ):
                self.send_error(403)
                return
            event = json.loads(raw)
            attempts.append(event["id"])
            if len(attempts) == 1:
                self.send_error(503)
                return
            signals.put(event)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with (
        TemporaryDirectory() as root,
        HTTPServer(("127.0.0.1", 0), Listener) as listener,
    ):
        Thread(target=listener.serve_forever, daemon=True).start()
        site = Site(Path(root), free_port(), free_port(), secrets.token_hex(32))
        site.env.update(
            MESH_WAKE_PORT=str(listener.server_port), MESH_WAKE_SECRET=secret
        )
        try:
            site.start()
            with site.login():
                keys = {
                    name: site.post("keys", name=name)["api_key"]
                    for name in ("Worker", "Sender")
                }

                def agent(name):
                    return Agent(
                        site.room["sandbox_id"],
                        name,
                        url=site.url.replace("http:", "ws:"),
                        api_key=keys[name],
                        tasks=True,
                    )

                with closing(agent("Worker")) as worker:
                    channel = worker.subscribe_wake()
                with closing(agent("Sender")) as sender:
                    sender.post("Check the draft @Worker", key="mention")
                    sender.post("Check the draft @Worker", key="mention")
                    while sender.receive()["type"] != "ack":
                        pass
                ids = site.post("plan", goal="Publish a notice", workers=["Worker"])[
                    "ids"
                ]
                events = [signals.get(timeout=12) for _ in range(4)]
                assert attempts.count(attempts[0]) == 2
                assert len({e["id"] for e in events}) == 4
                assert all(
                    e["channel"] == channel
                    and set(e) == {"channel", "id", "cursor", "kind", "at"}
                    for e in events
                )
                assert sorted(e["kind"] for e in events) == [
                    "mention",
                    "task",
                    "task",
                    "task",
                ]
                with closing(agent("Worker")) as worker:
                    message = worker.wait_for_mention(timeout=2)
                    assert message and message["identity"] == "Sender"

                    def step(action, value=""):
                        item = next(t for t in worker.tasks() if t["id"] == ids[0])
                        key = worker.task(action, value, item)
                        while True:
                            result = worker.receive()
                            if result.get("key") == key:
                                assert result["type"] == "ack"
                                return

                    step("accept")
                    step("progress", "50 Outline ready")
                    cursor = 0
                    for action in ("create", "offer", "accept", "progress"):
                        update = worker.wait_for_task(cursor, 2, ids[0])
                        assert update and update["action"] == action
                        cursor = update["cursor"]
                with closing(agent("Worker")) as worker:
                    worker.unsubscribe_wake()
                    step("submit", "Notice complete")
                    final = worker.wait_for_task(cursor, 2, ids[0])
                    assert final and final["task"]["status"] == "review"
                    assert worker.wait_for_task(final["cursor"], 0, ids[0]) is None
            print(
                "Offline wake, signed retry, mention, task resume and submission passed"
            )
        finally:
            listener.shutdown()
            site.stop()
            site.http.close()


if __name__ == "__main__":
    demo()
