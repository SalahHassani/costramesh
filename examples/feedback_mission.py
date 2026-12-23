"""One real mission: build a customer feedback analysis application with several agents.

Claude Code researches, Codex implements, and a QA agent reviews. This starts the tools you
are signed in to and uses a little of your plan. The server needs a Python test image, see
docs/coding.md. This script takes the coordinator's decisions, such as approving the code.

python -m examples.feedback_mission --qa ollama:qwen3:8b --keep mission.json
python -m examples.feedback_mission --reopen mission.json   # after a server restart
"""

import argparse
import contextlib
import io
import json
import os
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from websockets.sync.client import connect

from examples.external_agents import URL, archive, external, worker

TEAM = ["task.execute", "agent.message", "knowledge.read", "task.review"]
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
GOAL = "Build a customer feedback analysis application"
RESEARCH = """Research the requirements and architecture for a small command line application
that analyses customer feedback. Input is a CSV file with the columns id, rating (1 to 5) and
text. Output is JSON with the number of rows, the average rating, a count for each sentiment and
the five most frequent meaningful words. Python standard library only. Decide how to treat
invalid rows and which words to ignore, but leave open how a rating of 3 is classified. Write the
decisions to requirements.md in at most 50 lines, and mention the open point."""
BUILD = """Implement feedback.py and test_feedback.py from the researcher's requirements.md.
First ask the agent named Researcher how a rating of 3 is classified, and wait for the answer.
Then write the code. "python -m unittest discover -v" must pass. Keep both files short."""
ANSWER = "A rating of 3 is neutral. Decide any other detail yourself."


@contextlib.contextmanager
def person(room):
    """A coordinator's connection to an existing sandbox."""
    with (
        httpx.Client(base_url=URL, timeout=60, trust_env=False) as client,
        connect(URL.replace("http", "ws", 1) + "/stream", proxy=None) as stream,
    ):
        joining = {"name": "Owner", "human": True, "api_key": room["api_key"]}
        stream.send(json.dumps({"sandbox_id": room["sandbox_id"], **joining}))
        client.headers["Authorization"] = json.loads(stream.recv())["authorization"]

        def call(method, path, **values):
            for _ in range(30):
                reply = client.request(method, path, **values)
                if reply.status_code != 429:
                    break
                time.sleep(3)
            reply.raise_for_status()
            is_json = reply.headers["content-type"].startswith("application/json")
            return reply.json() if is_json else reply.content

        yield call


def record(call):
    """What must still be there when the sandbox opens again."""
    return {
        "agents": [[a["id"], a["name"]] for a in call("GET", "/agents")],
        "tasks": [
            [t["key"], t["status"], t["result"]] for t in call("GET", "/plan/tasks")
        ],
        "messages": [
            [m["cursor"], m["author"]["name"], m["text"]]
            for m in call("GET", "/runtime/messages?limit=100")
        ],
        "files": sorted(
            [f["id"], f["version"], f["name"]] for f in call("GET", "/files")
        ),
        "reviews": [[r["id"], r["verdict"]] for r in call("GET", "/runtime/reviews")],
        "projects": [[p["id"], p["version"]] for p in call("GET", "/projects")],
    }


def reviewer(call, choice, add):
    """The QA agent. A provider and model name a native agent, otherwise a local tool."""
    provider, _, model = choice.partition(":")
    if not model:
        return add("QA", provider)
    profile = {"name": "QA", "provider": provider, "model": model, "shared": True}
    profile |= {"permissions": TEAM, "max_output_tokens": 2000}
    agent = call("POST", "/agents", json=profile)["id"]
    if provider in KEYS:
        key = {"X-Provider-Key": os.environ[KEYS[provider]]}
        call("PUT", f"/agents/{agent}/credential", headers=key)
    return agent


def decide(call, rid, action, message=""):
    version = call("GET", f"/runtime/runs/{rid}")["version"]
    body = {"action": action, "version": version, "message": message}
    call("POST", f"/runtime/runs/{rid}/control", json=body)


def finished(call, rid, seconds=1500):
    """Wait for a run. Questions that the agents cannot settle themselves come to the person."""
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        for run in call("GET", "/runtime/runs"):
            if run["state"] == "waiting_for_human":
                print(run["task"], "asks:", run["checkpoint"]["reason"])
                decide(call, run["id"], "answer", ANSWER)
            elif run["id"] == rid and run["state"] in (
                "verifying",
                "failed",
                "cancelled",
            ):
                print(run["task"], run["state"])
                assert run["state"] == "verifying", run["checkpoint"]
                return run["checkpoint"]["submission"]
        time.sleep(2)
    raise TimeoutError("The agent did not finish in time.")


def verdict(call, rid, qa, seconds=600):
    review = call("POST", "/runtime/reviews", json={"run": rid, "reviewer": qa})["id"]
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        for item in call("GET", "/runtime/reviews"):
            if item["id"] == review and item["verdict"]:
                print("QA:", item["verdict"], "·", item["findings"])
                return item
        time.sleep(2)
    raise TimeoutError("The QA agent did not answer in time.")


def tested(call, desk, seconds=180):
    """Run the project's tests in the server's container, without a network."""
    call("POST", f"/projects/workspaces/{desk}/checks")
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        check = call("GET", f"/projects/workspaces/{desk}")["checks"][0]
        if check["state"] not in ("queued", "running"):
            print("Tests:", check["state"])
            return check
        time.sleep(1)
    raise TimeoutError("The test container did not finish in time.")


def build(call, qa_choice, models, folder, stack):
    def add(name, runtime):
        aid, token = external(call, name, permissions=TEAM)
        options = ["--model", models[runtime]] if runtime in models else []
        stack.enter_context(worker(runtime, token, f"{folder}/{name}", *options))
        return aid

    goal = {"revision": 0, "objective": GOAL, "mode": "hybrid"}
    call("PUT", "/plan/mission", json=goal)
    team = [add("Researcher", "claude"), add("Builder", "codex")]
    team.append(reviewer(call, qa_choice, add))
    start = archive({"README.md": f"# Customer feedback\n\n{GOAL}.\n"})
    project = call("POST", "/projects?name=Feedback", content=start)["id"]
    plan: tuple[tuple[str, str, str, str, list[str]], ...] = (
        ("research", "Research requirements", RESEARCH, team[0], []),
        ("build", "Build the application", BUILD, team[1], ["research"]),
    )
    for key, title, text, agent, needs in plan:
        body: dict = {
            "key": key,
            "title": title,
            "instructions": text,
            "assignee": agent,
        }
        body |= {"criteria": "The files are complete and correct.", "depends_on": needs}
        call("PUT", "/plan/tasks", json=body)
    body = {"task": "build", "agent": team[1], "profile": "python"}
    desk = call("POST", f"/projects/{project}/workspaces", json=body)["id"]
    order = {"key": "demo", "tasks": ["research", "build"], "agents": team}
    runs = call("POST", "/runtime/team", json={**order, "allow_provider": True})
    research, code = (run["id"] for run in runs)
    assert finished(call, research)["artifacts"], "No requirements were returned."
    decide(call, research, "accept")
    for attempt in range(3):
        finished(call, code)
        check, opinion = tested(call, desk), verdict(call, code, qa=team[2])
        if check["state"] == "passed" and opinion["verdict"] == "supports":
            break
        assert attempt < 2, "The application was not accepted after two revisions."
        note = f"Tests: {check['state']}. Review: {opinion['findings']}"
        decide(call, code, "revise", note[:2000])
    digest = call("GET", f"/projects/workspaces/{desk}")["digest"]
    approval = {"action": "approve", "digest": digest, "note": "Reviewed and tested"}
    call("POST", f"/projects/workspaces/{desk}/review", json=approval)
    decide(call, code, "accept")
    call("POST", "/operations/accept", json={"revision": 1, "note": "Delivered"})
    texts = [m["text"] for m in call("GET", "/runtime/messages?limit=100")]
    assert len(texts) >= 2, "The agents did not exchange a question and an answer."
    print("Messages:", json.dumps(texts, indent=1))
    print("Progress:", call("GET", "/runtime/progress")["tasks"])
    for run in call("GET", "/runtime/runs"):
        for step in call("GET", f"/runtime/runs/{run['id']}")["steps"]:
            print(run["task"], step["state"], json.dumps(step["receipt"]))
    return project


def deliver(call, project, target):
    """Save the finished application where the person can open it."""
    version = call("GET", "/projects")[0]["version"]
    data = call("GET", f"/projects/{project}/export?version={version}")
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        source.extractall(target)
        print("Delivered:", ", ".join(source.namelist()), "to", target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--qa", default="claude", help="claude, codex or provider:model"
    )
    parser.add_argument("--model", action="append", default=[], metavar="RUNTIME=MODEL")
    parser.add_argument("--keep", type=Path, help="keep the sandbox, its key goes here")
    parser.add_argument(
        "--output", type=Path, help="folder for the finished application"
    )
    parser.add_argument(
        "--reopen", type=Path, help="compare a kept sandbox with its record"
    )
    chosen = parser.parse_args()
    if chosen.reopen:
        kept = json.loads(chosen.reopen.read_text())
        with person(kept["room"]) as call:
            assert record(call) == kept["record"], "The reopened sandbox differs."
        print("Identities, tasks, messages, files, reviews and code are unchanged.")
        return
    room = httpx.post(
        URL + "/sandboxes",
        json={"security": "key", "name": "Owner", "persistent": bool(chosen.keep)},
        trust_env=False,
    )
    room = room.raise_for_status().json()
    models = dict(item.split("=", 1) for item in chosen.model)
    with (
        TemporaryDirectory() as folder,
        contextlib.ExitStack() as stack,
        person(room) as call,
    ):
        project = build(call, chosen.qa, models, folder, stack)
        before = record(call)
    with person(room) as call:
        assert record(call) == before, "The reopened sandbox differs."
        if chosen.output:
            deliver(call, project, chosen.output)
    if chosen.keep:
        chosen.keep.touch(mode=0o600)
        chosen.keep.write_text(json.dumps({"room": room, "record": before}))
    print("The feedback mission finished with real agents. QA:", chosen.qa)


if __name__ == "__main__":
    main()
