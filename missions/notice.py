"""Private notice missions. All changes run under server.access's room lock."""

import csv
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from missions import mission_log as log
from security import grants

PLAN = {"A": [], "B": [], "C": ["A", "B"], "D": ["C"], "E": ["C", "D"]}
DEMO = ["2027-06-12,community garden,09:00", "2027-06-12,community garden,10:00"]
FIELDS = ["date", "place", "local_time"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(Input):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    strict: bool = True
    fallback: bool = False
    reader: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    sources: list[str] = Field(default_factory=list, max_length=2)
    instruction: str = Field(
        default="Bring gloves.", pattern=r"^[\p{L}0-9 ,.?!'-]{1,100}$"
    )
    limit: int = Field(default=1200, ge=0, le=100000)
    minutes: int = Field(default=60, ge=1, le=1440)


class Change(Input):
    revision: int = Field(ge=1)
    action: Literal[
        "choose", "refresh", "cancel", "verify", "repair", "pause", "resume", "local"
    ]
    selected: Literal["A", "B"] | None = None
    reason: str = Field(default="", max_length=300)
    draft: str = Field(default="", max_length=500)


def validate(graph):
    if any(parent not in graph for parents in graph.values() for parent in parents):
        raise HTTPException(422, "Missing dependency")
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise HTTPException(422, "Circular dependency") from exc


def affected(graph, changed):
    result = set(changed)
    for task in validate(graph):
        if result.intersection(graph[task]):
            result.add(task)
    return sorted(result)


def extract(raw):
    try:
        header, row = list(
            csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        )
        day, place, time = row
        if (
            header != FIELDS
            or date.fromisoformat(day).isoformat() != day
            or not re.fullmatch(r"[\w .,'-]{1,60}", place)
            or not place.strip()
            or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time)
        ):
            raise ValueError
        return dict(zip(FIELDS, row, strict=True))
    except (ValueError, csv.Error) as exc:
        raise HTTPException(
            422,
            "Expected a two-line CSV with date,place,local_time and YYYY-MM-DD,venue,HH:MM.",
        ) from exc


def sources(db, room, actor, ids, policy):
    if not ids:
        return [
            {"id": name, "version": 1, "name": name + ".csv"}
            for name in ("Calendar", "Booking")
        ]
    if len(set(ids)) != 2:
        raise HTTPException(422, "Select two distinct files.")
    assignment = db.execute(
        "select a.name,a.powers,a.role,r.security from assignments a join rooms r on r.id=a.room where a.room=%s and a.name=%s",
        (room, actor),
    ).fetchone()
    rights = grants.rights(db, room, actor)
    if not policy.check(assignment, "resource.read", room) or not all(
        rights.get(i, {}).get("readable") for i in ids
    ):
        raise HTTPException(403, "Source unavailable")
    refs = []
    for fid in ids:
        name, v = db.execute(
            "select name,max(version) from files join versions using(room,id) where room=%s and id=%s group by name",
            (room, fid),
        ).fetchone()
        refs.append({"id": fid, "name": name, "version": v})
    return refs


def inputs_for(db, room, refs, changed, demo):
    inputs = {}
    for task in changed:
        i = "AB".index(task)
        if demo:
            data = ("date,place,local_time\n" + DEMO[i]).encode()
        else:
            ref = refs[i]
            row = db.execute(
                "select content from versions where room=%s and id=%s and version=%s and octet_length(content)<=4096",
                (room, ref["id"], ref["version"]),
            ).fetchone()
            if not row:
                raise HTTPException(422, "Use CSV files of at most 4 KiB.")
            data = row[0]
        inputs[task] = data
    return inputs


def parse(db, room, refs, changed, demo):
    inputs = inputs_for(db, room, refs, changed, demo)
    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(zip(inputs, pool.map(extract, inputs.values()), strict=True))


def render(fact, instruction):
    day = date.fromisoformat(fact["date"])
    return f"Join us at the {fact['place']} on {day.day} {day:%B %Y} at {fact['local_time']} local time. {instruction}"


def checks(state, text):
    fact = state["facts"][state["selected"]]
    expected = render(fact, state["instruction"])
    times = re.findall(r"\d\d:\d\d", text)
    return {
        "completeness": all(
            part in text
            for part in [
                fact["place"],
                fact["local_time"],
                date.fromisoformat(fact["date"]).strftime("%B %Y"),
                state["instruction"],
            ]
        ),
        "correctness": text == expected,
        "consistency": times == [fact["local_time"]],
        "evidence": bool(state["reason"])
        and len(state["refs"]) == 2
        and text == expected,
        "functionality": bool(text.strip()) and text.isprintable(),
        "format": len(text.split()) <= 60 and len(text.splitlines()) == 1,
    }


def record(db, room, actor, s, kind, **patch):
    log.append(db, room, s["id"], actor, s, kind, **patch)


def draft(db, room, actor, s, selected, reason):
    text = render(s["facts"][selected], s["instruction"])
    record(
        db,
        room,
        actor,
        s,
        "draft.staged",
        status="review",
        selected=selected,
        reason=reason,
        draft=text,
    )


def run(db, room, actor, s, refs):
    changed = [
        k for i, k in enumerate("AB") if not s.get("refs") or refs[i] != s["refs"][i]
    ]
    if not changed:
        raise HTTPException(409, "Sources unchanged")
    delegate = s["request"]["reader"] if not s.get("refs") else None
    if delegate:
        db.execute(
            "insert into reader_jobs(room,mission,reader) values(%s,%s,%s)",
            (room, s["id"], delegate),
        )
        changed_local = ["A"]
    else:
        db.execute(
            "delete from reader_jobs where room=%s and mission=%s", (room, s["id"])
        )
        changed_local = sorted(
            set(changed) | ({"B"} if "B" not in s.get("facts", {}) else set())
        )
        changed = changed_local
    facts = {
        **s.get("facts", {}),
        **parse(db, room, refs, changed_local, not s["sources"]),
    }
    record(
        db,
        room,
        actor,
        s,
        "sources.read",
        stale=False,
        refs=refs,
        facts=facts,
        status="assigned" if delegate else "waiting",
        selected=None,
        reason="",
        draft="",
        checks={},
        digest=None,
        repairs=0,
        affected=affected(PLAN, changed),
    )
    if not delegate and facts["A"] == facts["B"]:
        draft(db, room, actor, s, "A", "Both sources agree.")


def result(s):
    return {**s, "usage": log.usage(s), "plan": PLAN}


def load(db, room, actor, mid, policy, *, cancel=False, reading=False):
    row = db.execute(
        "select deadline<=clock_timestamp() from missions where room=%s and id=%s and owner=%s"
        + ("" if reading else " for update"),
        (room, mid, actor),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    s = log.read(db, room, mid)
    if cancel and not row[0]:
        return s, []
    refs = sources(db, room, actor, s["sources"], policy)
    if row[0] and s["status"] not in ("accepted", "failed", "cancelled"):
        s["status"] = "expired"
    s["stale"] = refs != s["refs"]
    return s, refs


class Reply(Input):
    version: Literal[1]
    revision: int = Field(ge=1)
    action: Literal["accept", "return", "decline"]
    fact: dict[str, str] | None = None


def eligible(db, room, name, ids, policy):
    assignment = db.execute(
        """select a.name,a.powers,a.role,r.security from assignments a
      join rooms r on r.id=a.room join member_keys k using(room,name)
      where a.room=%s and a.name=%s and not a.human and k.expires>clock_timestamp()""",
        (room, name),
    ).fetchone()
    if not assignment or not policy.check(assignment, "mission.work", room):
        raise HTTPException(403, "A protected agent with work access is required.")
    if ids and (
        not policy.check(assignment, "resource.read", room)
        or not grants.rights(db, room, name).get(ids[1], {}).get("readable")
    ):
        raise HTTPException(403, "Reader lacks access to the second source.")


def packet(db, room, mid, actor, policy, *, reading=False):
    row = db.execute(
        """select owner from reader_jobs j join missions m on m.id=j.mission and j.room=m.room
      join member_keys k on k.room=m.room and k.name=m.owner
      where j.room=%s and j.mission=%s and j.reader=%s and k.expires>clock_timestamp()""",
        (room, mid, actor),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    s, _ = load(db, room, row[0], mid, policy, reading=reading)
    eligible(db, room, actor, s["sources"], policy)
    if s["stale"] or s["status"] not in ("assigned", "running"):
        raise HTTPException(409, "Assignment unavailable")
    return s


def finish_reader(db, room, actor, s, fact):
    db.execute("delete from reader_jobs where room=%s and mission=%s", (room, s["id"]))
    facts = {**s["facts"], "B": fact}
    record(db, room, actor, s, "reader.completed", status="waiting", facts=facts)
    if facts["A"] == facts["B"]:
        draft(db, room, actor, s, "A", "Both sources agree.")


def worker_routes(router, access, policy):
    @router.get("/reader/jobs")
    def jobs(authorization: str = Header()):
        with access(authorization, "mission.inbox") as (db, room, actor):
            rows = db.execute(
                "select mission from reader_jobs where room=%s and reader=%s",
                (room, actor),
            )
            queue = []
            for (mid,) in rows:
                try:
                    s = packet(db, room, mid, actor, policy, reading=True)
                except HTTPException as error:
                    if error.status_code not in (403, 404, 409):
                        raise
                    continue
                queue.append(
                    {
                        "id": mid,
                        "version": 1,
                        "task": "B",
                        "operation": "extract",
                        "revision": s["revision"],
                        "deadline": s["deadline"],
                        "status": s["status"],
                    }
                )
            return queue

    @router.post("/reader/jobs/{mid}")
    def work(mid: str, body: Reply, authorization: str = Header()):
        with access(authorization, "mission.work") as (db, room, actor):
            s = packet(db, room, mid, actor, policy)
            if s["revision"] != body.revision:
                raise HTTPException(409, "Stale assignment")
            if body.action == "decline":
                db.execute(
                    "delete from reader_jobs where room=%s and mission=%s", (room, mid)
                )
                record(db, room, actor, s, "reader.declined", status="declined")
                if s["request"].get("fallback"):
                    fact = parse(db, room, s["refs"], ["B"], not s["sources"])["B"]
                    finish_reader(db, room, "system:local", s, fact)
                return {"status": "declined"}
            raw = inputs_for(db, room, s["refs"], ["B"], not s["sources"])["B"]
            expected = extract(raw)
            if body.action == "accept":
                if s["status"] == "assigned":
                    record(db, room, actor, s, "reader.accepted", status="running")
                return {
                    "id": mid,
                    "revision": s["revision"],
                    "version": 1,
                    "task": "B",
                    "ref": s["refs"][1],
                    "csv": raw.decode("utf-8-sig"),
                    "deadline": s["deadline"],
                    "model_tokens": 0,
                }
            if s["status"] != "running" or body.fact != expected:
                raise HTTPException(
                    409, "Accepted job and exact source fields required."
                )
            finish_reader(db, room, actor, s, expected)
            return {"status": "completed", "task": "B", "revision": s["revision"]}


def routes(access, policy):
    router = APIRouter()
    worker_routes(router, access, policy)

    @router.get("/missions/capabilities")
    def capabilities(authorization: str = Header()):
        with access(authorization, "mission.read") as (db, room, _actor):
            readers = db.execute(
                """select a.name from assignments a join member_keys k using(room,name)
                where a.room=%s and not a.human and a.role<>'observer' and k.expires>clock_timestamp()
                and 'mission.work'=any(a.powers) order by a.name""",
                (room,),
            )
            return {
                "version": 1,
                "template": "notice",
                "operations": ["extract", "reconcile", "render", "verify"],
                "strict": ["local"],
                "eligible_agents": [name for (name,) in readers],
            }

    @router.get("/missions")
    def listing(authorization: str = Header()):
        with access(authorization, "mission.read") as (db, room, actor):
            rows = db.execute(
                "select id,deadline from missions where room=%s and owner=%s order by created desc limit 50",
                (room, actor),
            )
            return [{"id": mid, "deadline": deadline} for mid, deadline in rows]

    @router.post("/missions")
    def start(body: Start, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            previous = db.execute(
                "select id from missions where room=%s and owner=%s and nonce=%s",
                (room, actor, body.key),
            ).fetchone()
            if previous:
                s, _ = load(db, room, actor, previous[0], policy)
                if s["request"] != body.model_dump():
                    raise HTTPException(409, "Key already used for a different request")
                return result(s)
            if not body.instruction.strip():
                raise HTTPException(422, "Enter an instruction.")
            refs = sources(db, room, actor, body.sources, policy)
            if body.reader and body.strict:
                raise HTTPException(409, "Strict budgets require local execution.")
            if body.reader:
                eligible(db, room, body.reader, body.sources, policy)
            mid = uuid4().hex
            deadline = db.execute(
                "insert into missions(room,id,owner,nonce,deadline) values(%s,%s,%s,%s,least((select expires from rooms where id=%s),now()+%s*interval '1 minute')) returning deadline",
                (room, mid, actor, body.key, room, body.minutes),
            ).fetchone()[0]
            s = {"revision": 0}
            log.append(
                db,
                room,
                mid,
                actor,
                s,
                "mission.created",
                id=mid,
                version=1,
                owner=actor,
                request=body.model_dump(),
                deadline=deadline.isoformat(),
                limit=body.limit,
                max_calls=2,
                status="active",
                sources=body.sources,
                instruction=body.instruction.strip(),
            )
            run(db, room, actor, s, refs)
            return result(s)

    @router.get("/missions/{mid}")
    def detail(mid: str, authorization: str = Header()):
        with access(authorization, "mission.read") as (db, room, actor):
            s, _ = load(db, room, actor, mid, policy, reading=True)
            events = db.execute(
                "select revision,kind,actor,at from mission_events where room=%s and mission=%s order by revision",
                (room, mid),
            )
            return {
                **result(s),
                "events": [
                    {"revision": n, "kind": k, "actor": a, "at": t}
                    for n, k, a, t in events
                ],
            }

    @router.post("/missions/{mid}")
    def change(mid: str, body: Change, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            action = body.action
            s, refs = load(db, room, actor, mid, policy, cancel=action == "cancel")
            status = s["status"]
            if body.revision != s["revision"] or status in (
                "expired",
                "accepted",
                "failed",
                "cancelled",
            ):
                raise HTTPException(
                    409, "Mission changed or closed. Reload before continuing."
                )
            if action == "cancel":
                db.execute(
                    "delete from reader_jobs where room=%s and mission=%s", (room, mid)
                )
                record(db, room, actor, s, "mission.cancelled", status="cancelled")
                return {"id": mid, "status": "cancelled", "revision": s["revision"]}
            elif action == "refresh" and status != "paused":
                run(db, room, actor, s, refs)
            elif action == "pause" and status != "paused":
                record(
                    db,
                    room,
                    actor,
                    s,
                    "mission.paused",
                    status="paused",
                    previous=status,
                )
            elif action == "resume" and status == "paused":
                record(db, room, actor, s, "mission.resumed", status=s["previous"])
            elif s["stale"]:
                raise HTTPException(409, "Sources changed. Refresh the plan first.")
            elif action == "local" and status in ("assigned", "running", "declined"):
                fact = parse(db, room, refs, ["B"], not s["sources"])["B"]
                finish_reader(db, room, actor, s, fact)
            elif (
                action == "choose"
                and status == "waiting"
                and body.selected
                and body.reason.strip()
            ):
                draft(db, room, actor, s, body.selected, body.reason.strip())
            elif (action == "verify" and status == "review") or (
                action == "repair" and status == "repair"
            ):
                repair = action == "repair"
                text = (
                    render(s["facts"][s["selected"]], s["instruction"])
                    if repair
                    else body.draft or s["draft"]
                )
                gates = checks(s, text)
                final = (
                    "accepted"
                    if all(gates.values())
                    else "failed"
                    if repair
                    else "repair"
                )
                record(
                    db,
                    room,
                    actor,
                    s,
                    "draft." + final,
                    status=final,
                    checks=gates,
                    draft=text,
                    repairs=int(repair),
                    affected=["D", "E"] if repair else ["E"],
                    digest=sha256(text.encode()).hexdigest(),
                )
            else:
                raise HTTPException(
                    409, "Action unavailable. Check your selection and reason."
                )
            return result(s)

    return router
