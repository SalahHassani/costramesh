"""What the next agent gets when a task moves: the state of the work, not only a note."""

import hashlib
import json

from psycopg.types.json import Jsonb

from core.work_records import event
from missions import contracts, planning

# What only the agent that leaves can say. Everything else the server knows itself.
PARTS = ("done", "remaining", "warnings")
KEPT = ("progress", "human_instruction", "finding", "question_asked", "answer")


def goal(db, room, run):
    """What was asked, and what an accepted result needs."""
    from agents.agent_runs import task

    item, mission = task(db, room, run["task"]), planning.mission(db, room) or {}
    contract = item.get("contract") or {}
    return {
        "mission": mission.get("objective", ""),
        "constraints": mission.get("constraints", ""),
        "task": item["title"],
        "objective": item["instructions"],
        "expected": contract.get("output", ""),
        "requirements": [entry["text"] for entry in contracts.to_judge(item)],
        "proof": contracts.requirements(item),
    }


def code(db, room, run):
    """The open workspace that moves along, and what its last tests said."""
    from missions.workspaces import changed_files, workspace

    row = db.execute(
        """select id from workspaces where room=%s and task=%s and agent=%s and state='open'
        order by created desc limit 1""",
        (room, run["task"], run["agent"]),
    ).fetchone()
    if not row:
        return {}
    item = workspace(db, room, row[0])
    tested = db.execute(
        """select state,number,digest=%s from workspace_checks where room=%s and workspace=%s
        order by created desc limit 1""",
        (item["digest"], room, item["id"]),
    ).fetchone()
    return {
        "id": str(item["id"]),
        "revision": item["head"],
        "digest": item["digest"],
        "base": item["base"],
        "newer_project_version": item["base"] != item["project_version"],
        "changed": sorted(changed_files(item["base_tree"], item["tree"])["files"]),
        "review_note": item["note"],
        "tests": {
            "state": tested[0],
            "revision": tested[1],
            "of_this_revision": tested[2],
        }
        if tested
        else "never run",
    }


def knowledge(db, room, run):
    """Shared records that this task produced. The next agent finds others by itself."""
    return [
        {"id": f"M-{number}", "title": title, "state": state}
        for number, title, state in db.execute(
            """select number,title,state from shared_memory_now
            where room=%s and task=%s and visibility='sandbox'
              and state in ('proposed','unverified','verified') order by number desc limit 8""",
            (room, run["task"]),
        )
    ]


def pack(db, room, run, reason, parts=None):
    """Collect it from the run that ends. What the agent says stays marked as its claim."""
    seen = run["checkpoint"]
    name = db.execute(
        "select name from agents where room=%s and id=%s", (room, run["agent"])
    ).fetchone()
    earlier = seen.get("handover")
    submitted = seen.get("submission") or {}
    files = [
        {"file": file, "version": version, "name": path, "sha256": sha}
        for file, version, path, sha in db.execute(
            """select distinct on (f.name) a.file,a.version,f.name,a.sha from run_artifacts a
            join files f on f.room=a.room and f.id=a.file
            where a.room=%s and a.run=%s order by f.name,a.attempt desc nulls last,a.version desc
            limit 40""",
            (room, run["id"]),
        )
    ]
    said = {part: str((parts or {}).get(part) or "")[:2000] for part in PARTS}
    packet = {
        "from": name[0] if name else "an earlier agent",
        "run": str(run["id"]),
        "attempts": run["step_count"],
        "reason": str(reason)[:1000],
        "state": run["state"],
        "goal": goal(db, room, run),
        "last_progress": str(seen.get("progress") or "")[:1000],
        "last_result": str(submitted.get("summary") or "")[:2000],
        "limitations": str(submitted.get("limitations") or "")[:1000],
        "notes": [item for item in seen.get("journal", []) if item.get("kind") in KEPT][
            -6:
        ],
        "files": files,
        "code": code(db, room, run),
        "memory": knowledge(db, room, run),
        **said,
        # A lost worker cannot say anything. The next agent should know what it never heard.
        "not_said": [part for part in PARTS if not said[part].strip()],
    }
    packet = {key: value for key, value in packet.items() if value}
    if files:
        packet["folder"] = folder(packet)
    if earlier:
        # One step back is enough to understand a chain. More would only repeat itself.
        packet["before"] = {
            key: earlier[key]
            for key in ("from", "reason", "done", "remaining", "warnings")
            if key in earlier
        }
    return packet


def brief(packet):
    """The same for the next agent. It gets the goal with its task, so not here again."""
    return {key: value for key, value in packet.items() if key != "goal"}


def folder(packet):
    return "handover-" + packet["run"][:8]


def give(db, room, run, packet):
    """Hand it to the new run, and note what was handed over."""
    row = db.execute(
        """update agent_runs set checkpoint=checkpoint||jsonb_build_object('handover',%s::jsonb)
        where room=%s and id=%s returning task,agent""",
        (Jsonb(packet), room, run),
    ).fetchone()
    event(
        db,
        room,
        row[0],
        "system",
        "agent.handover",
        run=str(run),
        agent=str(row[1]),
        previous=packet["run"],
        sha256=hashlib.sha256(json.dumps(packet, sort_keys=True).encode()).hexdigest(),
        parts=sorted(packet),
        not_said=packet.get("not_said", []),
        files=len(packet.get("files", [])),
    )
