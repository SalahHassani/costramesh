"""Repeatable benchmark missions against a running server.

Nothing here runs in ordinary CI. A hosted provider needs MESH_LIVE_ALLOW_PAID=1, its key
in the environment and an explicit token budget. Expected results stay in this process
and never enter a model request.
"""

import argparse
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from websockets.sync.client import connect

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
PERMISSIONS = [
    "task.execute",
    "knowledge.read",
    "knowledge.publish",
    "agent.message",
    "task.review",
]


@dataclass(frozen=True)
class Work:
    key: str
    role: str
    instructions: str
    criteria: str
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Mission:
    objective: str
    tasks: tuple[Work, ...]
    expected: tuple[str, ...]
    answer: str = ""
    language: str | None = None
    files: dict[str, str] = field(default_factory=dict)


SOURCES = {
    "source-a.txt": "Station log A. The pump was replaced on 4 March. Flow afterwards was 42 litres per minute.\n",
    "source-b.txt": "Station log B. The pump was replaced on 6 March. Flow afterwards was 42 litres per minute.\n",
}
MISSIONS = {
    "research": Mission(
        "Report when the station pump was replaced and what the flow was afterwards. Name any conflict.",
        (
            Work("source-a", "Researcher A", "Read source-a.txt and publish its facts as a finding.", "Facts name the file."),
            Work("source-b", "Researcher B", "Read source-b.txt and publish its facts as a finding.", "Facts name the file."),
            Work("report", "Writer", "Combine both results. State agreement and conflict.", "Both dates and the flow appear.", ("source-a", "source-b")),
        ),
        ("4 March", "6 March", "42"),
        files=SOURCES,
    ),
    "multilingual": Mission(
        "Lies die deutsche Quelle und erstelle einen deutschen Bericht.",
        (
            Work("quelle", "Researcher", "Read quelle.txt and list its facts in English with the original terms.", "Every fact keeps its German term."),
            Work("bericht", "Writer", "Schreibe den Bericht auf Deutsch.", "Der Bericht nennt Wartungsintervall und Druck.", ("quelle",)),
        ),
        ("Wartungsintervall", "90", "6 bar"),
        language="de",
        files={"quelle.txt": "Das Wartungsintervall beträgt 90 Tage. Der zulässige Druck ist 6 bar.\n"},
    ),
    "human": Mission(
        "Write one release notice for the audience a coordinator chooses.",
        (
            Work("notice", "Writer", "Ask a coordinator which audience to write for before writing.", "The notice names the chosen audience."),
            Work("inventory", "Analyst", "List the three primary colours.", "Three colours are listed."),
        ),
        ("operators",),
        answer="Write it for operators.",
    ),
}  # fmt: skip


class Desk:
    """One disposable protected room, driven through the public API."""

    def __init__(self, url):
        self.http = httpx.Client(base_url=url, timeout=60)
        self.room = self.call(
            "POST",
            "/sandboxes",
            {"security": "key", "persistent": False, "name": "Bench"},
        )
        self.socket = connect(url.replace("http", "ws", 1) + "/stream", max_size=None)
        self.socket.send(
            json.dumps(
                {
                    "sandbox_id": self.room["sandbox_id"],
                    "name": "Bench",
                    "human": True,
                    "api_key": self.room["api_key"],
                }
            )
        )
        self.http.headers["Authorization"] = json.loads(self.socket.recv())[
            "authorization"
        ]

    def call(self, method, path, body=None, **values):
        return (
            self.http.request(method, path, json=body, **values)
            .raise_for_status()
            .json()
        )

    def close(self):
        self.socket.close()
        self.http.post(
            "/admin",
            json={
                "sandbox_id": self.room["sandbox_id"],
                "owner": self.room["owner"],
                "action": "close",
            },
        )
        self.http.close()


def setup(desk, mission, team, provider, model, budget, key):
    desk.call("PUT", "/usage/budget", {"tokens": budget})
    desk.call(
        "PUT",
        "/plan/mission",
        {
            "revision": 0,
            "objective": mission.objective,
            "output_language": mission.language,
        },
    )
    for name, text in mission.files.items():
        desk.http.post(
            "/files", content=text.encode(), headers={"X-Filename": name}
        ).raise_for_status()
    agents: dict[str, str] = {}
    for work in mission.tasks:
        role = work.role if team == "multi" else "Generalist"
        if role not in agents:
            agent = desk.call(
                "POST",
                "/agents",
                {
                    "name": role,
                    "shared": True,
                    "provider": provider,
                    "model": model,
                    "permissions": PERMISSIONS,
                    "token_budget": budget,
                    "languages": [mission.language] if mission.language else [],
                },
            )
            agents[role] = agent["id"]
            if key:
                desk.http.put(
                    f"/agents/{agent['id']}/credential", headers={"X-Provider-Key": key}
                ).raise_for_status()
            for tool in ("file.read", "file.search"):
                desk.call(
                    "PUT",
                    f"/tools/registry/{tool}/grants",
                    {"agent": agent["id"], "version": "1"},
                )
        desk.call(
            "PUT",
            "/plan/tasks",
            {
                "key": work.key,
                "title": work.key,
                "instructions": work.instructions,
                "criteria": work.criteria,
                "depends_on": list(work.after),
                "assignee": agents[role],
            },
        )
    for work in mission.tasks:
        desk.call(
            "POST",
            "/runtime/runs",
            {
                "key": work.key,
                "task": work.key,
                "allow_provider": True,
                "publish_findings": True,
                "connected_tools": ["file.read", "file.search"],
                "max_steps": 8,
            },
        )


def drive(desk, mission, seconds):
    """Answer questions and accept submissions, as the benchmark's scripted coordinator."""
    deadline = time.monotonic() + seconds
    questions = 0
    while time.monotonic() < deadline:
        runs = desk.call("GET", "/runtime/runs")
        for run in runs:
            action = {"verifying": "accept", "waiting_for_human": "answer"}.get(
                run["state"]
            )
            if action:
                questions += action == "answer"
                desk.call(
                    "POST",
                    f"/runtime/runs/{run['id']}/control",
                    {
                        "action": action,
                        "version": run["version"],
                        "message": mission.answer or "Use your best judgment.",
                    },
                )
        if all(run["state"] in ("completed", "failed", "cancelled") for run in runs):
            break
        if any(run["state"] in ("failed", "indeterminate") for run in runs):
            break
        time.sleep(1)
    return questions


def counted(receipts, name):
    """A total only where there are steps and each has a count. A missing one is not nothing."""
    values = [item.get(name) for item in receipts]
    return sum(values) if values and None not in values else None


def measure(desk, mission, questions, elapsed):
    details = [
        desk.call("GET", f"/runtime/runs/{run['id']}")
        for run in desk.call("GET", "/runtime/runs")
    ]
    tasks = {item["key"]: item for item in desk.call("GET", "/plan/tasks")}
    steps = [step for run in details for step in run["steps"]]
    receipts = [step["receipt"] or {} for step in steps]
    calls = desk.call("GET", "/tools/executions")
    results = " ".join(item["result"] or "" for item in tasks.values())
    found = [term for term in mission.expected if term.casefold() in results.casefold()]
    completed = sum(item["status"] == "completed" for item in tasks.values())
    usage = desk.call("GET", "/usage")
    inputs = [(call["tool"], call["input_digest"]) for call in calls]
    return {
        "completed_tasks": completed,
        "tasks": len(tasks),
        "expected_facts_found": len(found),
        "expected_facts": len(mission.expected),
        "model_steps": len(steps),
        "failed_steps": sum(step["state"] != "completed" for step in steps),
        "input_tokens": counted(receipts, "input_tokens"),
        "output_tokens": counted(receipts, "output_tokens"),
        "cached_tokens": counted(receipts, "cached_tokens"),
        "steps_without_counts": sum(
            item.get("input_tokens") is None or item.get("output_tokens") is None
            for item in receipts
        ),
        "charged_tokens": usage["charged_tokens"],
        "tokens_per_accepted_task": round(usage["charged_tokens"] / completed)
        if completed
        else None,
        "tool_calls": len(calls),
        "failed_tool_calls": sum(call["state"] != "completed" for call in calls),
        "repeated_tool_calls": len(inputs) - len(set(inputs)),
        "messages": len(desk.call("GET", "/runtime/messages")),
        "questions_asked": questions,
        "seconds": round(elapsed, 1),
        "review": "Scripted acceptance. A person must judge quality and unsupported claims.",
    }


def authorize(provider, budget):
    """Refuse a hosted call unless the operator opted in with a key and a budget."""
    if budget < 1:
        raise SystemExit("Set a positive token budget with --budget.")
    if provider not in KEYS:
        return ""
    if os.getenv("MESH_LIVE_ALLOW_PAID") != "1":
        raise SystemExit("Set MESH_LIVE_ALLOW_PAID=1 to authorize paid model calls.")
    key = os.getenv(KEYS[provider], "")
    if not key:
        raise SystemExit(f"Set {KEYS[provider]} first.")
    return key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission", choices=sorted(MISSIONS))
    parser.add_argument(
        "--provider", required=True, choices=("openai", "anthropic", "ollama")
    )
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--budget", type=int, required=True, help="token ceiling per variant"
    )
    parser.add_argument("--team", choices=("single", "multi", "both"), default="both")
    parser.add_argument("--url", default="http://127.0.0.1:8787")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    key = authorize(options.provider, options.budget)
    mission = MISSIONS[options.mission]
    report = {
        "mission": options.mission,
        "provider": options.provider,
        "model": options.model,
    }
    for team in ("single", "multi") if options.team == "both" else (options.team,):
        desk = Desk(options.url)
        try:
            began = time.monotonic()
            setup(
                desk,
                mission,
                team,
                options.provider,
                options.model,
                options.budget,
                key,
            )
            questions = drive(desk, mission, options.seconds)
            report[team] = measure(desk, mission, questions, time.monotonic() - began)
        finally:
            desk.close()
    text = json.dumps(report, indent=2)
    print(text)
    if options.output:
        options.output.write_text(text)


if __name__ == "__main__":
    main()
