"""Check an external worker against the agent contract, in a sandbox of its own.

Start CostraMesh, then name the command that starts your worker. It gets MESH_URL and
MESH_WORKER_TOKEN, and its agent gets small tasks in plain words:
python -m examples.worker_check -- python my_worker.py
A worker with a real model uses a little of your plan.
"""

import argparse
import contextlib
import os
import subprocess
import sys
import time

from examples.external_agents import URL, external, owner

ENDED = ("verifying", "waiting_for_human", "failed", "cancelled")


class Check:
    def __init__(self, call, start, seconds=180):
        self.call, self.start, self.seconds = call, start, seconds
        self.agent, self.token = external(call, "Checked worker")
        self.passed = True

    def wait(self, test, what):
        limit = time.monotonic() + self.seconds
        while time.monotonic() < limit:
            if found := test():
                return found
            time.sleep(0.2)
        raise AssertionError(what)

    def run(self, rid):
        return self.call("GET", f"/runtime/runs/{rid}")

    def control(self, rid, action, **values):
        body = {"action": action, "version": self.run(rid)["version"], **values}
        self.call("POST", f"/runtime/runs/{rid}/control", json=body)

    def give(self, key, instructions):
        self.call(
            "PUT",
            "/plan/tasks",
            json={
                "key": key,
                "title": "Check: " + key,
                "instructions": instructions,
                "criteria": "The instructions are followed.",
                "assignee": self.agent,
            },
        )
        body = {"key": key, "task": key, "allow_provider": True}
        return self.call("POST", "/runtime/runs", json=body)["id"]

    def ended(self, rid, state):
        run = self.wait(
            lambda: (now := self.run(rid))["state"] in ENDED and now,
            "The run did not end in time.",
        )
        assert run["state"] == state, (
            f"The run is {run['state']}, not {state}: "
            f"{run['checkpoint'].get('reason') or 'no reason given'}"
        )
        return run

    def step(self, name, action):
        try:
            action()
        except AssertionError as error:
            self.passed = False
            print(f"FAILED  {name}: {error}")
        else:
            print(f"passed  {name}")

    def connects(self):
        def online():
            found = {item["agent"]: item for item in self.call("GET", "/gateway")}
            return found[self.agent]["workers"]

        self.wait(online, "It did not register.")

    def submits(self):
        rid = self.give("file", "Return one file named hello.txt that says hello.")
        report = self.ended(rid, "verifying")["checkpoint"]["submission"]
        names = [item["name"] for item in report.get("artifacts", [])]
        assert names == ["hello.txt"], f"The returned files are {names}."
        assert report["summary"].strip(), "The report has no summary."

    def asks(self):
        rid = self.give(
            "question",
            "Ask a person which colour to use. Do not guess. When you have the answer, "
            "submit a result that names the colour.",
        )
        self.ended(rid, "waiting_for_human")
        self.control(rid, "answer", message="Turquoise")
        report = self.ended(rid, "verifying")["checkpoint"]["submission"]
        assert "turquoise" in report["summary"].lower(), "The answer was not used."

    def stops(self):
        rid = self.give("cancelled", "Count slowly to one million, one step at a time.")
        self.wait(lambda: self.run(rid)["state"] == "running", "It did not start.")
        self.control(rid, "cancel")
        # A worker that ignores the stop is still busy and does not take this task.
        after = self.give("after", "Submit a result that says ready.")
        self.ended(after, "verifying")
        assert self.run(rid)["state"] == "cancelled", "The cancelled run changed."

    def returns(self):
        rid = self.give("again", "Submit a result that says back again.")
        self.ended(rid, "verifying")

    def all(self):
        with self.start(self.token):
            self.step("connects with its credential", self.connects)
            if not self.passed:
                return False
            self.step("does a task and returns a file", self.submits)
            self.step("asks a person and uses the answer", self.asks)
            self.step("stops when a person cancels", self.stops)
        with self.start(self.token):
            self.step("works again after a restart", self.returns)
        return self.passed


def command(arguments):
    @contextlib.contextmanager
    def start(token):
        environment = {**os.environ, "MESH_URL": URL, "MESH_WORKER_TOKEN": token}
        process = subprocess.Popen(arguments, env=environment)
        try:
            yield
        finally:
            process.terminate()
            try:
                process.wait(30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    return start


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=180, help="limit for each step")
    parser.add_argument("worker", nargs="+", help="the command that starts the worker")
    chosen = parser.parse_args()
    with owner() as call:
        mission = {"revision": 0, "objective": "Check one external worker"}
        call("PUT", "/plan/mission", json=mission)
        passed = Check(call, command(chosen.worker), chosen.seconds).all()
    print("The worker follows the contract." if passed else "The worker needs changes.")
    sys.exit(not passed)
