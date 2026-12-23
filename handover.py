"""What the next agent gets when a task moves: the state of the work, not only a note."""

from psycopg.types.json import Jsonb

PARTS = ("done", "remaining", "warnings")
KEPT = ("progress", "human_instruction", "finding", "question_asked", "answer")


def pack(db, room, run, reason, parts=None):
    """Collect it from the run that ends. Everything here is a claim of that agent."""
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
    packet = {
        "from": name[0] if name else "an earlier agent",
        "run": str(run["id"]),
        "attempts": run["step_count"],
        "reason": str(reason)[:1000],
        "last_progress": str(seen.get("progress") or "")[:1000],
        "last_result": str(submitted.get("summary") or "")[:2000],
        "notes": [item for item in seen.get("journal", []) if item.get("kind") in KEPT][
            -6:
        ],
        "files": files,
        **{part: str((parts or {}).get(part) or "")[:2000] for part in PARTS},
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


def folder(packet):
    return "handover-" + packet["run"][:8]


def give(db, room, run, packet):
    db.execute(
        """update agent_runs set checkpoint=checkpoint||jsonb_build_object('handover',%s::jsonb)
        where room=%s and id=%s""",
        (Jsonb(packet), room, run),
    )
