#!/usr/bin/env python3
"""Solves the tasks of examples.validation in place of a model.

Started as claude or codex it answers like that tool. Started by its own name it is an
Ollama server on this computer.
"""

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import scripted_cli


def totals(text):
    found: dict[str, int] = {}
    for region, amount in re.findall(r"^(\w+),(\d+)$", text, re.MULTILINE):
        found[region] = found.get(region, 0) + int(amount)
    return found


def stated(text):
    return json.loads(re.findall(r"ANSWER (\{.*\})", text)[-1])


def solve(context):
    """The report a perfect agent would give."""
    title, text = context["task"], context["instructions"]
    if context["review"]:
        claim = context["review"]["claim"]
        # A test of the revision after a dispute sets this.
        right = totals(claim) == stated(claim) and not os.getenv("SCRIPTED_DISPUTE")
        verdict = "supports" if right else "disputes"
        rest = [] if right else ["The totals do not match the table."]
        checks = [
            {
                "id": item["id"],
                "result": "met" if right else "not_met",
                "how": "Added up the table again",
            }
            for item in context["review"]["requirements"]
        ]
        choice = {
            "verdict": verdict,
            "confidence": "high",
            "disagreements": rest,
            "checks": checks,
        }
        return "submit", "Added up again.", {"verdict": choice}
    if title == "Split and combine" and not context["dependency_results"]:
        tasks = [
            {
                "key": f"part-{abs(hash(part)) % 10**8}",
                "title": "Sum the table",
                "instructions": "Add up. End with ANSWER.\n" + part,
                "criteria": "Correct totals",
                "depends_on": [],
                "assignee": mate["id"],
            }
            for part, mate in zip(
                text.split("TABLE ")[1:], context["teammates"], strict=False
            )
        ]
        return "delegate", "Two tables, two teammates.", {"tasks": tasks}
    if title == "Split and combine":
        answer: dict = {}
        for item in context["dependency_results"]:
            for region, amount in stated(item["result"]).items():
                answer[region] = answer.get(region, 0) + amount
    elif title == "Find the leader":
        found = stated(context["dependency_results"][0]["result"])
        order = sorted(found, key=lambda region: -found[region])
        answer = {"region": order[0], "lead": found[order[0]] - found[order[1]]}
    elif title == "Publish the totals":
        found = totals(text)
        sheet = re.findall(r"sheet (\w+)", text)[0]
        finding = {"title": f"Totals of sheet {sheet}", "content": json.dumps(found)}
        return "submit", "Done.\nANSWER " + json.dumps(found), {"findings": [finding]}
    elif title == "Use the totals":
        sheet = re.findall(r"sheet (\w+)", text)[0]
        source = next(i for i in context["shared_evidence"] if sheet in i["title"])
        found = json.loads(source["content"])
        least = min(found, key=lambda region: found[region])
        answer = {"region": least, "total": found[least]}
        cited = {"evidence": [source["id"]]}
        return "submit", "Done.\nANSWER " + json.dumps(answer), cited
    elif title == "Repair median":
        code = Path("stats.py").read_text()
        body = "    half = len(ordered) // 2\n    return (ordered[half] + ordered[~half]) / 2\n"
        code = code.replace("    return ordered[len(ordered) // 2]\n", body)
        Path("stats.py").write_text(code)
        return "submit", "Repaired.", {}
    else:
        answer = totals(text)
    if title == "Sum after a break":
        time.sleep(3)
    return "submit", "Done.\nANSWER " + json.dumps(answer), {}


def act(prompt):
    outcome, summary, rest = solve(json.loads(prompt.split("CONTEXT\n", 1)[1]))
    if "tasks" in rest:
        rest = {"delegation": {"tasks": rest["tasks"], "wait": True}}
    return scripted_cli.report(outcome, summary, **rest)


def native(context):
    """The same report as an action of a native agent."""
    outcome, summary, rest = solve(context)
    if outcome == "delegate":
        return {"action": "delegate", "rationale": summary, "tasks": rest["tasks"]}
    if "verdict" in rest:
        return {"action": "review", "findings": summary, **rest["verdict"]}
    told = [item.get("kind") for item in context["recent_checkpoints"]]
    if rest.get("findings") and "finding" not in told:
        return {"action": "finding", **rest["findings"][0]}
    return {
        "action": "submit",
        "summary": summary,
        "evidence": rest.get("evidence", []),
    }


class Ollama(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply({})

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        messages = json.loads(self.rfile.read(size))["messages"]
        action = native(json.loads(messages[-1]["content"]))
        message = {"role": "assistant", "content": json.dumps(action)}
        used = {"prompt_eval_count": 90, "eval_count": 9}
        self.reply({"message": message, **used})

    def reply(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    name = Path(sys.argv[0]).name
    if name in ("claude", "codex"):
        scripted_cli.act = act
        getattr(scripted_cli, name)(sys.argv[1:])
    else:
        ThreadingHTTPServer(("127.0.0.1", 11434), Ollama).serve_forever()
