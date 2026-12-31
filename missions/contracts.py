"""What a task's result must contain, checked by the server and not by the agent."""

import csv
import io
import json
from fnmatch import fnmatchcase
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core.work_records import event
from missions.review_records import reviews

FilePattern = Annotated[
    str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\\]+$")
]
Line = Annotated[str, Field(max_length=300, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
ENDINGS = {
    "json": (".json",),
    "csv": (".csv",),
    "markdown": (".md", ".markdown"),
    "text": (".txt", ".md"),
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output: str = Field(default="", max_length=1000)
    format: Literal["", "text", "markdown", "json", "csv"] = ""
    files: list[FilePattern] = Field(default_factory=list, max_length=12)
    # What must be true, and what must not happen. A program cannot decide either, so a
    # reviewer or the person who accepts the result has to say so for each of them.
    conditions: list[Line] = Field(default_factory=list, max_length=12)
    failures: list[Line] = Field(default_factory=list, max_length=8)
    verification: str = Field(default="", max_length=500)
    tests: bool = False
    evidence: int = Field(default=0, ge=0, le=8)
    other_model: bool = False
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


def readable(kind, content):
    """Whether this content really is of the format that its name promises."""
    try:
        text = content.decode()
        if "\x00" in text or not text.strip():
            return False
        if kind == "json":
            json.loads(text)
        elif kind == "csv":
            rows = [row for row in csv.reader(io.StringIO(text), strict=True) if row]
            return len(rows[0]) > 1 and all(len(row) == len(rows[0]) for row in rows)
    except (ValueError, RecursionError, csv.Error):
        return False
    return True


def formatted(db, room, submission, kind):
    """The returned files of that format, or the text of the result when there are none."""
    files = [
        item
        for item in submission.get("artifacts", [])
        if item["name"].lower().endswith(ENDINGS[kind])
    ]
    if not files:
        return not submission.get("artifacts") and readable(
            kind, submission["summary"].encode()
        )
    contents = [
        db.execute(
            "select content from versions where room=%s and id=%s and version=%s",
            (room, item["file"], item["version"]),
        ).fetchone()
        for item in files
    ]
    return all(row and readable(kind, bytes(row[0])) for row in contents)


def to_judge(task):
    """The parts of a task that need a judgement, with the ids that reviewers answer."""
    contract = Contract.model_validate(task.get("contract") or {})
    found = [("criteria", task["criteria"])]
    if contract.output:
        found.append(("output", contract.output))
    found += [(f"C{n}", text) for n, text in enumerate(contract.conditions, 1)]
    found += [
        (f"F{n}", "Must not happen: " + text)
        for n, text in enumerate(contract.failures, 1)
    ]
    return [{"id": key, "text": text} for key, text in found]


def judged(db, room, run):
    """What independent reviewers of exactly this result found, by requirement."""
    found: dict[str, str] = {}
    for review in reviews(db, room, run["id"]):
        if not review["exact"] or review["resolution"] == "overruled":
            continue
        for item in review["checks"] or []:
            # One reviewer who found a problem outweighs another who did not see it.
            if item["result"] == "not_met" or item["id"] not in found:
                found[item["id"]] = item["result"]
    return found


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
    if contract.format:
        found.append(
            (
                f"A result in the format {contract.format}",
                formatted(db, room, submission, contract.format),
            )
        )
    if contract.tests:
        found.append(("Passed tests of this exact code", passed))
    if contract.evidence:
        cited = len({item["id"] for item in submission["evidence"]})
        found.append(
            (f"{contract.evidence} cited findings", cited >= contract.evidence)
        )
    result = [{"text": text, "met": bool(met), "by": "server"} for text, met in found]
    if contract.conditions or contract.failures:
        known = judged(db, room, run)
        result += [
            {**item, "met": known.get(item["id"]) == "met", "by": "judgement"}
            | ({"disputed": True} if known.get(item["id"]) == "not_met" else {})
            for item in to_judge({"criteria": "", "contract": contract.model_dump()})
            if item["id"][0] in "CF"
        ]
    return result


def check(db, room, run, actor, contract, waived, reason, confirmed=False):
    """Refuse a result that misses a requirement, unless a person says why it is enough."""
    if not contract:
        return
    if contract.get("second_person") and actor == run["actor"]:
        raise HTTPException(
            409, "Somebody other than the person who started this run must accept it."
        )
    found = points(db, room, run, contract)
    # A person may vouch for what needs a judgement, unless a reviewer found the opposite.
    vouched = [
        item["text"]
        for item in found
        if confirmed
        and item["by"] == "judgement"
        and not item["met"]
        and not item.get("disputed")
    ]
    if vouched:
        event(
            db,
            room,
            run["task"],
            actor,
            "agent.contract.confirmed",
            run=str(run["id"]),
            confirmed=vouched,
        )
    missing = [
        item["text"]
        for item in found
        if not item["met"] and item["text"] not in vouched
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
            ("format", contract.get("format")),
            ("tests", contract.get("tests")),
            ("evidence", contract.get("evidence")),
            ("conditions", contract.get("conditions") or contract.get("failures")),
            ("a second person", contract.get("second_person")),
            ("reviews", task.get("reviews")),
            ("artifact checks", task.get("file_checks")),
        )
        if needed
    ]
