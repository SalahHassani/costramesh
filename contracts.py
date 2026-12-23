"""What a task's result must contain, checked by the server and not by the agent."""

from fnmatch import fnmatchcase
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

FilePattern = Annotated[
    str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\\]+$")
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output: str = Field(default="", max_length=1000)
    files: list[FilePattern] = Field(default_factory=list, max_length=12)
    tests: bool = False
    evidence: int = Field(default=0, ge=0, le=8)
    second_person: bool = False


def code(db, room, run):
    """The exact code of a result: its changed files, and whether its tests passed."""
    named = run["checkpoint"]["submission"].get("workspace") or {}
    row = db.execute(
        """select r.tree,b.tree,exists(select 1 from workspace_checks c where c.room=w.room
            and c.workspace=w.id and c.digest=r.digest and c.state='passed')
        from workspaces w join workspace_revisions r on r.room=w.room and r.workspace=w.id
          and r.number=coalesce(%s,w.head)
        join project_versions b on b.room=w.room and b.project=w.project and b.version=w.base
        where w.room=%s and w.task=%s and w.agent=%s and w.state<>'rejected'
          and (%s::uuid is null or w.id=%s) order by w.created desc limit 1""",
        (
            named.get("revision"),
            room,
            run["task"],
            run["agent"],
            *2 * (UUID(named["id"]) if named else None,),
        ),
    ).fetchone()
    if not row:
        return [], False
    tree, base, passed = row
    return [path for path in tree if tree[path] != base.get(path)], passed


def points(db, room, run, contract):
    """Each requirement of a submitted result, and whether the server found it met."""
    contract = Contract.model_validate(contract or {})
    submission = run["checkpoint"].get("submission")
    if not submission:
        return []
    changed, passed = code(db, room, run)
    names = [*(item["name"] for item in submission.get("artifacts", [])), *changed]
    found = [
        (
            f"The file {pattern}",
            any(fnmatchcase(name, pattern) for name in names),
        )
        for pattern in contract.files
    ]
    if contract.tests:
        found.append(("Passed tests of this exact code", passed))
    if contract.evidence:
        cited = len({item["id"] for item in submission["evidence"]})
        found.append(
            (f"{contract.evidence} cited findings", cited >= contract.evidence)
        )
    return [{"text": text, "met": bool(met)} for text, met in found]


def check(db, room, run, actor, contract, waived, reason):
    """Refuse a result that misses a requirement, unless a person says why it is enough."""
    from planning import event

    if not contract:
        return
    if contract.get("second_person") and actor == run["actor"]:
        raise HTTPException(
            409, "Somebody other than the person who started this run must accept it."
        )
    missing = [
        item["text"] for item in points(db, room, run, contract) if not item["met"]
    ]
    if not missing:
        return
    if not waived:
        raise HTTPException(409, "The result still misses: " + ", ".join(missing))
    if not reason.strip():
        raise HTTPException(422, "Say why you accept it without these requirements.")
    event(
        db,
        room,
        run["task"],
        actor,
        "agent.contract.waived",
        run=str(run["id"]),
        reason=reason,
        missing=missing,
    )


def requirements(task):
    """What a result of this task must prove. A bare 'done' cannot prove any of it."""
    contract = task.get("contract") or {}
    return [
        name
        for name, needed in (
            ("files", contract.get("files")),
            ("tests", contract.get("tests")),
            ("evidence", contract.get("evidence")),
            ("a second person", contract.get("second_person")),
            ("reviews", task.get("reviews")),
            ("artifact checks", task.get("file_checks")),
        )
        if needed
    ]
