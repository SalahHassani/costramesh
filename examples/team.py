"""Three workers build a small Markdown welcome page. No external calls by default."""

import os
from contextlib import ExitStack, closing
from time import monotonic

import httpx

from costramesh import Agent
from examples.agent import answer

GOAL = "Write a welcome page for a community garden"
NAMES = ["Aster", "Brook", "Cedar"]
SAMPLES = [
    "Include the garden name, meeting time and a welcome for beginners.",
    "# Maple Garden\n\nJoin us on Saturdays at 10 am. Beginners are welcome!",
    "Checked the title, time and invitation for beginners. All three are present.",
]
INSTRUCTIONS = [
    "Write three concise acceptance criteria.",
    "Draft a small Markdown welcome page using the criteria.",
    "Review the draft against the criteria. Report any missing items.",
]


def wait_task(agent, status, tid=None):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        msg = agent.receive()
        if msg["type"] == "error":
            raise RuntimeError(msg["message"])
        if msg["type"] == "tasks":
            for t in msg["items"]:
                if (
                    t["status"] == status
                    and (not tid or t["id"] == tid)
                    and (tid or "accept" in t["actions"])
                ):
                    return t
    raise TimeoutError(status)


def workers(stack, room):
    return [
        stack.enter_context(closing(Agent(room, name, tasks=True))) for name in NAMES
    ]


def deliver(agent, index, live=False):
    task = wait_task(agent, "offered")
    agent.task("accept", item=task)
    active = wait_task(agent, "active", task["id"])
    prior = []
    for item in agent.files():
        prior.append(agent.download(item).decode())
    output = SAMPLES[index]
    if live:
        provider = ["openai", "anthropic", "ollama"][index]
        prompt = "\n".join(
            [GOAL, INSTRUCTIONS[index], "Keep it under 100 words.", *prior]
        )
        output = answer(
            provider, prompt, os.environ[provider.upper() + "_MODEL"]
        ).strip()
    if not output:
        raise ValueError("No result")
    filename = ["criteria.txt", "welcome.md", "review.txt"][index]
    file = agent.upload(filename, output.encode())
    assert agent.download(file).decode() == output
    agent.remember(output[:1800], filename)
    agent.post(output[:3500])
    agent.task("submit", filename, item=active)
    wait_task(agent, "review", task["id"])
    return task["id"]


def demo(live=False):
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as c:
        room = c.post("/sandboxes").raise_for_status().json()
        try:
            with ExitStack() as stack:
                lead = stack.enter_context(
                    closing(
                        Agent(
                            room["sandbox_id"],
                            "Planner",
                            tasks=True,
                            role="coordinator",
                        )
                    )
                )
                team = workers(stack, room["sandbox_id"])
                ids = lead.plan(GOAL, NAMES)
                for i, worker in enumerate(team):
                    tid = deliver(worker, i, live)
                    assert tid == ids[i]
                    lead.task("approve", item=wait_task(lead, "review", tid))
                    wait_task(lead, "done", tid)
                assert len(lead.files()) == len(lead.workspace()["memory"]) == 3
                print("Three deliveries passed", "(live)" if live else "(scripted)")
        finally:
            c.post("/admin", json={**room, "action": "close"}).raise_for_status()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Send example prompts and prior outputs to three providers.",
    )
    demo(parser.parse_args().live)
