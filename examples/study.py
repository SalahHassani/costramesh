"""Compare one agent, an agent with a reviewer, and a team, on the same 20 tasks.

python -m examples.study run --agent claude=haiku --repeats 3 --output study/raw.json
python -m examples.study sheet study/raw.json
python -m examples.study score study/raw.json

`run` uses your plan or a provider key: 20 tasks, three ways and three repeats are 180
tasks and up to about 420 agent runs. `sheet` writes what a judge reads, without any
sign of which way produced an answer. `score` needs every item judged. With --scripted,
programs stand in for models: that tests the script and measures nothing.

The method is in docs/study.md.
"""

import argparse
import contextlib
import csv
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import httpx

from examples.external_agents import URL
from examples.feedback_mission import decide, person
from examples.performance import running
from examples.validation import ENDED, Bench, said, stand_ins

TASKS = Path(__file__).with_name("study_tasks.json")
CONFIGS = ("single", "reviewed", "team")
# The same for all three ways: the total tokens of one task, and its revisions.
BUDGET = 120_000
AGENT_NAMES = re.compile(r"\b(?:(?:Claude|Codex|Ollama|Anthropic|Openai) \d+|Author)\b")
# Otherwise an answer tells the judge how it was made.
ALONE = "Write only the answer, and do not mention other agents, drafts or reviews."
FIELDS = ("item", "accepted", "corrections", "comment")


def load_tasks():
    return json.loads(TASKS.read_text())


# Running


def single(bench, names, task):
    key = bench.give(names[0], task["title"], task["instructions"])
    return bench.finish(bench.start(key))


def reviewed(bench, names, task):
    """The author works, a second agent reviews, and one revision answers a dispute."""
    author, reviewer = names[0], names[1]
    key = bench.give(author, task["title"], task["instructions"])
    rid = bench.start(key)
    run = bench.finish(rid)
    if run["state"] != "verifying":
        return run
    body = {"run": rid, "reviewer": bench.agents[reviewer]}
    review = bench.call("POST", "/runtime/reviews", json=body)["id"]
    row: dict = {}
    end = time.monotonic() + bench.limit
    while not row.get("verdict"):
        if time.monotonic() > end:
            raise TimeoutError("The review gave no verdict.")
        time.sleep(0.5 if bench.scripted else 2)
        rows = bench.call("GET", "/runtime/reviews")
        row = next(item for item in rows if item["id"] == review)
    if row["verdict"] != "supports":
        given = json.dumps([row.get("findings"), row.get("disagreements")])
        text = (
            f"A reviewer found this. Correct what is right about it. {ALONE}\n{given}"
        )
        decide(bench.call, rid, "revise", text[:4000])
        bench.revised = True
        run = bench.finish(rid)
    return run


def team(bench, names, task):
    """Two members work apart, and the lead combines what they did."""
    lead, first, second = names[0], names[1], names[2]
    text = task["instructions"]
    facts = bench.give(
        first,
        task["title"] + ": facts",
        "List the facts, rules and traps that a good answer must respect. Do not write "
        f"the answer itself.\n\n{text}",
    )
    draft = bench.give(second, task["title"] + ": draft", text)
    parts = [bench.start(facts), bench.start(draft)]
    for rid in parts:
        run = bench.finish(rid)
        if run["state"] == "verifying":
            decide(bench.call, rid, "accept")
        elif run["state"] != "completed":
            return run
    whole = bench.give(
        lead,
        task["title"],
        "Write the final answer. Use your teammates' facts and draft, and correct them "
        f"where they are wrong. {ALONE}\n\n{text}",
        [facts, draft],
    )
    return bench.finish(bench.start(whole))


WAYS = {"single": (single, 1), "reviewed": (reviewed, 2), "team": (team, 3)}


@contextlib.contextmanager
def sandbox(folder, agent, size, scripted, limit, budget):
    """A sandbox of its own with `size` agents of the same kind and model."""
    body = {"security": "key", "name": "Owner"}
    room = httpx.post(URL + "/sandboxes", json=body, trust_env=False)
    with (
        person(room.raise_for_status().json()) as call,
        contextlib.ExitStack() as stack,
    ):
        goal = {"revision": 0, "objective": "Do the task well", "mode": "automatic"}
        call("PUT", "/plan/mission", json=goal)
        call("PUT", "/usage/limits", json={"scope": "mission", "tokens": budget})
        bench = Bench(call, folder, stack, scripted, limit)
        for _ in range(size):
            bench.add(agent, "study")
        yield bench, list(bench.agents)


def measure(bench, runs):
    """What the runs of one attempt used, from the server's own reports."""
    found: dict = {"tokens": 0, "unknown_cost_attempts": 0, "runs": len(runs)}
    costs: dict[str, list] = {"reported_usd": [], "estimated_usd": []}
    for rid in runs:
        report = bench.report({"id": rid})
        found["tokens"] += report["tokens"]["input_tokens"]
        found["tokens"] += report["tokens"]["output_tokens"]
        found["unknown_cost_attempts"] += report["cost"]["attempts_of_unknown_cost"]
        for name, values in costs.items():
            if report["cost"][name] is not None:
                values.append(float(report["cost"][name]))
    for name, values in costs.items():
        found[name] = round(sum(values), 6) if values else None
    return found


def attempt(folder, agent, config, task, repeat, scripted, limit, budget):
    record = {"task": task["id"], "config": config, "repeat": repeat}
    record |= {"answer": "", "failure": "", "seconds": None, "tokens": 0, "runs": 0}
    record |= {"reported_usd": None, "estimated_usd": None, "unknown_cost_attempts": 0}
    way, size = WAYS[config]
    try:
        with sandbox(folder, agent, size, scripted, limit, budget) as (bench, names):
            started = time.monotonic()
            try:
                run = way(bench, names, task)
                record["seconds"] = round(time.monotonic() - started, 1)
                record["answer"] = said(run)
                record["revised"] = getattr(bench, "revised", False)
                if run["state"] not in ENDED[:2]:
                    reason = run["checkpoint"].get("reason") or ""
                    record["failure"] = f"{run['state']}: {reason}"[:300]
            finally:
                # An attempt that failed used tokens too. Every run counts, once.
                runs = bench.call("GET", "/runtime/runs")
                record |= measure(bench, [run["id"] for run in runs])
    except (httpx.HTTPError, TimeoutError, KeyError) as error:
        record["failure"] = f"{type(error).__name__}: {error}"[:300]
    return record


def commit():
    found = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return found.stdout.strip() or None


def run_study(chosen):
    agent = "ollama:scripted" if chosen.scripted else chosen.agent
    tasks = load_tasks()[: chosen.tasks]
    order = [
        (repeat, task, config)
        for repeat in range(1, chosen.repeats + 1)
        for task in tasks
        for config in CONFIGS
    ]
    # A random order, so that a slow hour or a changed model hits all ways alike.
    random.Random(chosen.seed).shuffle(order)
    result = {
        "schema": "costramesh.study/1",
        "scripted": chosen.scripted,
        "date": time.strftime("%Y-%m-%d"),
        "commit": commit(),
        "agent": agent,
        "repeats": chosen.repeats,
        "token_budget_per_task": chosen.budget,
        "seed": chosen.seed,
        "records": [],
    }
    chosen.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        if chosen.scripted:
            stack.enter_context(stand_ins(folder))
        for number, (repeat, task, config) in enumerate(order):
            place = f"{folder}/{number}"
            if chosen.scripted:
                os.makedirs(place)
                for tool in ("claude", "codex"):
                    Path(place, tool).symlink_to(Path(folder, tool).resolve())
            found = attempt(
                place,
                agent,
                config,
                task,
                repeat,
                chosen.scripted,
                chosen.timeout,
                chosen.budget,
            )
            result["records"].append(found)
            # Written after every task, so that a stopped study keeps what it paid for.
            chosen.output.write_text(json.dumps(result, indent=1) + "\n")
            print(f"{task['id']:18} {config:9} {found['failure'] or 'done'}")


# Judging


def blind(records, seed):
    """What the judge reads, the form to fill in, and the key that stays with you."""
    tasks = {task["id"]: task for task in load_tasks()}
    order = list(records)
    random.Random(seed).shuffle(order)
    text = [
        "# Judging sheet",
        "",
        "For each item: is the answer acceptable as it is (yes or no), and how many",
        "things would you have to correct before you could use it? Judge each item on",
        "its own. Do not try to guess how it was made.",
    ]
    form = [",".join(FIELDS)]
    key = {}
    for number, record in enumerate(order, 1):
        item = f"I{number:03}"
        key[item] = {name: record[name] for name in ("task", "config", "repeat")}
        task = tasks[record["task"]]
        answer = AGENT_NAMES.sub("an agent", record["answer"]) or "(no answer)"
        text += ["", f"## {item}", "", "### Task", "", task["instructions"], ""]
        text += ["### A good answer", "", *[f"- {c}" for c in task["checks"]], ""]
        text += ["### Answer", "", "~~~~", answer, "~~~~"]
        form.append(f"{item},,,")
    return "\n".join(text) + "\n", "\n".join(form) + "\n", key


def read_form(path):
    found = {}
    with path.open(newline="") as source:
        for row in csv.DictReader(source):
            accepted = (row["accepted"] or "").strip().lower()
            corrections = (row["corrections"] or "").strip()
            if accepted in ("yes", "no") and corrections.isdigit():
                found[row["item"]] = {
                    "accepted": accepted == "yes",
                    "corrections": int(corrections),
                }
    return found


def write_sheet(path):
    result = json.loads(path.read_text())
    text, form, key = blind(result["records"], random.SystemRandom().randrange(2**32))
    folder = path.with_name(path.stem + "-sheet")
    folder.mkdir(exist_ok=True)
    if (folder / "judgments.csv").exists():
        raise SystemExit(f"{folder} holds a form already. It is not replaced.")
    (folder / "sheet.md").write_text(text)
    (folder / "judgments.csv").write_text(form)
    path.with_name(path.stem + "-key.json").write_text(json.dumps(key, indent=1))
    print(f"Give the judge {folder} only. Keep the key and {path.name} to yourself.")


# Results


def total(values):
    known = [value for value in values if value is not None]
    return round(sum(known), 6) if known else None


def score(records, key, judgments):
    missing = [item for item in key if item not in judgments]
    if missing:
        raise ValueError(f"{len(missing)} items are not judged, such as {missing[0]}.")
    verdicts = {
        (place["task"], place["config"], place["repeat"]): judgments[item]
        for item, place in key.items()
    }
    # A study that stopped early has tasks that one way never tried. Counting them would
    # compare the ways on different work.
    done = {(r["task"], r["repeat"], r["config"]) for r in records}
    whole = {
        (task, repeat)
        for task, repeat, _ in done
        if all((task, repeat, config) in done for config in CONFIGS)
    }
    left_out = [r for r in records if (r["task"], r["repeat"]) not in whole]
    records = [r for r in records if (r["task"], r["repeat"]) in whole]
    if not records:
        raise ValueError("No task was tried in all three ways.")
    configs: dict = {}
    shares: dict = {}
    for config in CONFIGS:
        mine = [record for record in records if record["config"] == config]
        given = [verdicts[r["task"], config, r["repeat"]] for r in mine]
        accepted = sum(one["accepted"] for one in given)
        cost = total([total([r["reported_usd"], r["estimated_usd"]]) for r in mine])
        seconds = [r["seconds"] for r in mine if r["seconds"] is not None]
        configs[config] = {
            "judged": len(given),
            "accepted": accepted,
            "failed_to_finish": sum(bool(r["failure"]) for r in mine),
            "corrections": sum(one["corrections"] for one in given),
            "tokens": sum(r["tokens"] for r in mine),
            "known_usd": cost,
            "unknown_cost_attempts": sum(r["unknown_cost_attempts"] for r in mine),
            "median_seconds": median(seconds) if seconds else None,
        }
        for record, one in zip(mine, given, strict=True):
            shares.setdefault(record["task"], {}).setdefault(config, []).append(
                one["accepted"]
            )
    # Repeats of one task are not independent, so the ways are compared task by task.
    against = {}
    for config in CONFIGS[1:]:
        counts = {"better": 0, "same": 0, "worse": 0}
        for found in shares.values():
            ours = sum(found[config]) / len(found[config])
            theirs = sum(found["single"]) / len(found["single"])
            word = "better" if ours > theirs else "worse" if ours < theirs else "same"
            counts[word] += 1
        against[config] = counts
    return {
        "configs": configs,
        "against_single": against,
        "left_out": sorted({f"{r['task']} {r['repeat']}" for r in left_out}),
    }


def summary(result):
    columns = list(next(iter(result["configs"].values())))
    lines = ["| Way | " + " | ".join(columns) + " |", "|---" * (len(columns) + 1) + "|"]
    for config, found in result["configs"].items():
        values = ["unknown" if found[c] is None else str(found[c]) for c in columns]
        lines.append(f"| {config} | " + " | ".join(values) + " |")
    lines.append("")
    for config, counts in result["against_single"].items():
        name = "team" if config == "team" else "reviewed agent"
        if counts["better"] <= counts["worse"]:
            said_ = f"The {name} did not do better than one agent."
        else:
            said_ = (
                f"The {name} did better than one agent on more tasks than it did worse."
            )
        lines.append(
            f"{said_} Tasks better, same, worse: {counts['better']}, "
            f"{counts['same']}, {counts['worse']}."
        )
    if result["left_out"]:
        lines.append(
            "Left out, because not every way tried them: "
            f"{len(result['left_out'])} task and repeat pairs."
        )
    lines.append(
        "A difference of a few tasks can be chance. One judge's view is one view."
    )
    return "\n".join(lines) + "\n"


def show(path):
    result = json.loads(path.read_text())
    key = json.loads(path.with_name(path.stem + "-key.json").read_text())
    form = path.with_name(path.stem + "-sheet") / "judgments.csv"
    try:
        found = score(result["records"], key, read_form(form))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    if result["scripted"]:
        print("SCRIPTED agents. This tests the script and is not a benchmark result.\n")
    print(summary(found))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run")
    run.add_argument("--agent", default="", help="such as claude=haiku or ollama:NAME")
    run.add_argument("--scripted", action="store_true")
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument("--tasks", type=int, default=20)
    run.add_argument("--budget", type=int, default=BUDGET, help="tokens per task")
    run.add_argument("--timeout", type=int, default=600, help="seconds per run")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--output", type=Path, required=True)
    for name in ("sheet", "score"):
        actions.add_parser(name).add_argument("results", type=Path)
    chosen = parser.parse_args()
    if chosen.action == "sheet":
        return write_sheet(chosen.results)
    if chosen.action == "score":
        return show(chosen.results)
    if chosen.scripted == bool(chosen.agent):
        parser.error("Name one --agent, or use --scripted without one.")
    if chosen.output.exists():
        parser.error(f"{chosen.output} exists. Results that were paid for stay.")
    if "MESH_URL" in os.environ:
        return run_study(chosen)
    # A server of its own, so that nothing else changes the numbers.
    with TemporaryDirectory() as folder, running(folder) as (url, _):
        command = [sys.executable, "-m", "examples.study", *sys.argv[1:]]
        done = subprocess.run(command, check=False, env={**os.environ, "MESH_URL": url})
    raise SystemExit(done.returncode)


if __name__ == "__main__":
    main()
