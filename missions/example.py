"""A first mission that needs no model, no key and no container.

The project is a tiny synthetic one that ships with CostraMesh. The builder and the reviewer
are scripted, and everything they say is labelled as a simulation. The check is real: this
computer runs the bundled test on the bundled code, before and after the fix. Nothing a
person or a model wrote is ever run here.
"""

import difflib
import hashlib
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Header, HTTPException

from core.work_records import event
from knowledge import resources
from missions import planning
from security.access_control import protected

ACTOR = "system:example"
OBJECTIVE = "Example: fix the order total of a small shop"
BUG = '''def total(prices, percent_off):
    """Order total in cents after a percentage discount."""
    return sum(prices) - percent_off
'''
FIX = BUG.replace(
    "return sum(prices) - percent_off",
    "return sum(prices) * (100 - percent_off) // 100",
)
TEST = """import unittest

from ticket import total


class Totals(unittest.TestCase):
    def test_percentage(self):
        self.assertEqual(total([2000, 3000], 10), 4500)

    def test_no_discount(self):
        self.assertEqual(total([1000], 0), 1000)
"""
PATCH = "".join(
    difflib.unified_diff(
        BUG.splitlines(True),
        FIX.splitlines(True),
        "a/ticket.py",
        "b/ticket.py",
    )
)
COMMAND = "python -m unittest test_ticket"
TASKS: tuple[tuple[str, str, list[str]], ...] = (
    ("example-fix", "Fix the order total", []),
    ("example-review", "Check the fix independently", ["example-fix"]),
)


def check(source):
    """Run the bundled test on one of the two bundled versions of the code."""
    with TemporaryDirectory() as folder:
        Path(folder, "ticket.py").write_text(source)
        Path(folder, "test_ticket.py").write_text(TEST)
        try:
            done = subprocess.run(
                [sys.executable, "-E", "-s", "-m", "unittest", "test_ticket"],
                cwd=folder,
                check=False,
                env={},
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "unavailable"
    return "passed" if done.returncode == 0 else "failed"


def status(db, room):
    """Where the example stands, and the one thing that is next. Reads only."""
    mission = planning.mission(db, room)
    tasks = {item["key"]: item for item in planning.task_rows(db, room)}
    mine = bool(mission and mission["objective"] == OBJECTIVE)
    # A goal that has no tasks yet gives way to the example. The sandbox keeps its name.
    untouched = not tasks and not mine
    step: dict | None = None
    if not mission or untouched:
        step = {"action": "start", "label": "Start the example"}
    elif mine:
        for key, title, _ in TASKS:
            item = tasks.get(key)
            if item and item["status"] == "completed" and not item["accepted"]:
                step = {
                    "action": "accept_task",
                    "task": key,
                    "revision": item["revision"],
                    "label": "Accept: " + title,
                }
                break
        accepted = db.execute(
            "select accepted_revision=revision from primary_missions where room=%s",
            (room,),
        ).fetchone()[0]
        if not step and not accepted:
            step = {
                "action": "accept_mission",
                "revision": mission["revision"],
                "label": "Accept the mission",
            }
    return {"available": mine or untouched, "started": mine, "next": step}


def preview(db, room):
    return {
        "simulated": True,
        "objective": OBJECTIVE,
        "files": {"ticket.py": BUG, "test_ticket.py": TEST},
        "roles": [
            "A scripted builder changes ticket.py.",
            "A scripted reviewer runs the test again on its own.",
            "You decide whether to accept.",
        ],
        "permissions": "No agent key, provider key or network access is used.",
        "isolation": "The bundled test runs in a temporary folder on this computer, "
        "not in a container. Only code that ships with CostraMesh is run.",
        "cost": "No model is called, so there are no charges.",
        "needs": "Nothing to install or configure.",
        **status(db, room),
    }


def routes(access):
    router = APIRouter(prefix="/example")

    @router.get("")
    def look(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return preview(db, room)

    @router.post("/start")
    def start(authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            found = status(db, room)
            if not found["available"]:
                raise HTTPException(
                    409,
                    "This sandbox has its own mission. Try the example in a new one.",
                )
            if found["started"]:
                return preview(db, room)
        # The checks take a moment, so the sandbox is not held while they run.
        before, after = check(BUG), check(FIX)
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            found = status(db, room)
            if found["started"] or not found["available"]:
                return preview(db, room)
            write(db, room, actor, before, after)
            return preview(db, room)

    return router


def write(db, room, actor, before, after):
    """Everything in one transaction, so a lost connection leaves all of it or none."""
    current = planning.mission(db, room)
    planning.save_mission(
        db,
        room,
        actor,
        planning.Mission(
            revision=current["revision"] if current else 0, objective=OBJECTIVE
        ),
    )
    files = [
        {**resources.append(db, room, ACTOR, "example-" + name, text.encode()), **path}
        for name, text, path in (
            ("ticket.py", FIX, {"path": "ticket.py"}),
            ("test_ticket.py", TEST, {"path": "test_ticket.py"}),
            ("fix.patch", PATCH, {}),
        )
    ]
    results = (
        (
            "SIMULATED builder. The discount was subtracted as cents instead of a "
            f"percentage. Changed one line of ticket.py. Check `{COMMAND}`: {before} "
            f"before the change, {after} after it (run on this computer)."
        ),
        (
            "SIMULATED reviewer. The change matches the expected totals and leaves an "
            f"order without discount unchanged. Own run of `{COMMAND}`: {after}. "
            "Not checked: negative prices and discounts above 100."
        ),
    )
    for (key, title, needs), result in zip(TASKS, results, strict=True):
        planning.save_task(
            db,
            room,
            actor,
            planning.Task(
                revision=0,
                key=key,
                title=title,
                instructions="Part of the built-in example.",
                criteria="The bundled test passes.",
                depends_on=needs,
                # The review may look at the fix before a person has accepted it.
                inputs="provisional" if needs else "accepted",
            ),
        )
        db.execute(
            """update work_tasks set status='completed',result=%s,revision=revision+1
            where room=%s and key=%s""",
            (result, room, key),
        )
        event(
            db,
            room,
            key,
            ACTOR,
            "task.completed",
            result=result,
            simulated=True,
            checks=[
                {"command": COMMAND, "state": before, "on": "before the change"},
                {"command": COMMAND, "state": after, "on": "after the change"},
            ],
            files=files if not needs else [],
            base={}
            if needs
            else {
                "ticket.py": hashlib.sha256(BUG.encode()).hexdigest(),
                "test_ticket.py": hashlib.sha256(TEST.encode()).hexdigest(),
            },
        )
