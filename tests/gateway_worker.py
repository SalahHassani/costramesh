"""A scripted external worker that speaks the real gateway protocol over HTTP."""

import io
import zipfile
from uuid import uuid4

from office_team import WORK, agent


def connect(client, headers, name, permissions=WORK, **profile):
    """Register an external agent, issue its credential and start one worker."""
    aid = agent(client, headers, name, permissions, provider="external", **profile)
    return aid, Worker(client, credential(client, headers, aid)["token"])


def credential(client, headers, aid, **values):
    return (
        client.post(f"/gateway/agents/{aid}/credentials", headers=headers, json=values)
        .raise_for_status()
        .json()
    )


def archive(**files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as target:
        for path, text in files.items():
            target.writestr(path.replace("__", "/").replace("_py", ".py"), text)
    return data.getvalue()


class Worker:
    def __init__(self, client, token, runtime="fixture", instance=None, slots=1):
        self.client, self.token = client, token
        self.instance = instance or str(uuid4())
        self.runtime, self.slots = runtime, slots

    def send(self, method, path, lease=None, **values):
        headers = {"Authorization": "Bearer " + self.token, **values.pop("headers", {})}
        if lease:
            headers["X-Lease"] = lease
        return self.client.request(
            method, "/gateway/worker/" + path, headers=headers, **values
        )

    def register(self):
        return self.send(
            "POST",
            "register",
            json={
                "instance": self.instance,
                "runtime": self.runtime,
                "version": "1.0",
                "environment": {"host": "test"},
                "slots": self.slots,
            },
        )

    def claim(self, key=None):
        return (
            self.send(
                "POST",
                "claim",
                json={"instance": self.instance, "key": key or uuid4().hex},
            )
            .raise_for_status()
            .json()
        )

    def beat(self, *jobs):
        return self.send(
            "POST",
            "heartbeat",
            json={
                "instance": self.instance,
                "runs": [{"run": job["run"], "lease": job["lease"]} for job in jobs],
            },
        )

    def on(self, job, action, method="POST", **values):
        return self.send(method, f"runs/{job['run']}/{action}", job["lease"], **values)

    def finish(
        self, job, outcome="submit", summary="Done", key=None, extra=None, **report
    ):
        return self.on(
            job,
            "finish",
            json={
                "key": key or uuid4().hex,
                "report": {"outcome": outcome, "summary": summary, **report},
                "usage": {
                    "model": "fixture",
                    "input_tokens": 1200,
                    "output_tokens": 80,
                },
                **(extra or {}),
            },
        )

    def upload(self, job, name, data):
        return self.on(
            job, "artifacts", "PUT", content=data, headers={"X-Filename": name}
        )
