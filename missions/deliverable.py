"""One accepted mission as a package that someone outside the sandbox can read and check.

The package is built from the stored acceptance, with today's access rules applied again.
It never runs code, publishes a file or calls a provider, and it holds no instructions,
prompts, keys or internal addresses. The same accepted state gives the same bytes.
"""

import hashlib
import io
import json
import zipfile

from fastapi import APIRouter, Header, HTTPException, Response

from core import redaction
from missions import workspaces
from security.access_control import protected

FORMAT = "costramesh.deliverable/1"
LIMIT = 20 * 1024 * 1024

# Stands alone: the receiver runs it with any Python 3, without CostraMesh.
VERIFY = '''"""python verify.py            check that the package is complete and unchanged
python verify.py FOLDER     also apply the changes to a copy of the base in FOLDER"""
import hashlib, json, pathlib, sys

here = pathlib.Path(__file__).parent
manifest = json.loads((here / "manifest.json").read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


bad = [f["path"] for f in manifest["files"] if digest(here / f["path"]) != f["sha256"]]
if bad:
    sys.exit("Changed or missing: " + ", ".join(bad))
print("Package is complete:", len(manifest["files"]), "files")
if len(sys.argv) > 1:
    target = pathlib.Path(sys.argv[1]).resolve()
    changes = manifest["changes"]
    for change in changes:
        place = (target / change["path"]).resolve()
        if target not in place.parents:
            sys.exit("Unsafe path: " + change["path"])
        if digest(place) != change["base_sha256"]:
            sys.exit("This is not the recorded base: " + change["path"])
    for change in changes:
        place = target / change["path"]
        if change["file"] is None:
            place.unlink()
        else:
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes((here / change["file"]).read_bytes())
    print("Applied", len(changes), "changes. Run the checks listed in SUMMARY.md.")
'''


def sha(content):
    return hashlib.sha256(content).hexdigest()


def clean(text):
    return redaction.redact({"text": text or ""})["text"]


def latest(db, room):
    row = db.execute(
        """select d.id,d.revision,d.digest,d.manifest,d.actor,d.note,d.created
        from mission_acceptances d join primary_missions m on m.room=d.room
          and m.accepted_revision=d.revision
        where d.room=%s and m.revision=d.revision and d.reopened is null
        order by d.created desc limit 1""",
        (room,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Accept the mission first. Nothing else is exported.")
    names = ["decision", "mission", "digest", "record", "by", "note", "at"]
    return dict(zip(names, row, strict=True))


def build(db, room):
    """The files of the package, and what had to be left out."""
    accepted = latest(db, room)
    record = accepted["record"]
    files: dict[str, bytes] = {}
    changes: list = []
    left_out: list[str] = []
    checks: list = []
    tasks: list = []

    def change(path, content, base):
        name = None
        if content is not None:
            name = "files/" + path
            files[name] = content
        changes.append({"path": path, "base_sha256": base, "file": name})

    for entry in record["tasks"]:
        key = entry["task"]
        found = db.execute(
            "select result from work_tasks where room=%s and key=%s", (room, key)
        ).fetchone()
        result = (found and found[0]) or ""
        same = sha(result.encode()) == entry["result"]
        if not same:
            left_out.append(f"{key}: the accepted result text is no longer available")
        events = db.execute(
            """select payload from work_events where room=%s and task=%s
            and kind='task.completed' and payload ? 'checks' order by cursor desc limit 1""",
            (room, key),
        ).fetchone()
        given = (events and events[0]) or {}
        base = given.get("base") or {}
        checks += [
            {"task": key, **item, "how": "executed"} for item in given.get("checks", [])
        ]
        checks += [
            {
                "task": key,
                "command": item["file"],
                "state": item["state"],
                "how": "recorded",
            }
            for item in entry.get("checks", [])
        ]
        for item in entry.get("files") or []:
            row = db.execute(
                """select v.content,f.restricted from versions v join files f using(room,id)
                where v.room=%s and v.id=%s and v.version=%s""",
                (room, str(item.get("file") or item.get("id")), item["version"]),
            ).fetchone()
            if not row or row[1]:
                left_out.append(f"{key}: one file is restricted or was removed")
                continue
            path = item.get("path")
            if path:
                change(path, bytes(row[0]), base.get(path))
            else:
                files[f"artifacts/{key}/{item['name']}"] = bytes(row[0])
        desk = entry.get("workspace")
        if desk:
            try:
                work = workspaces.workspace(db, room, desk["id"])
            except HTTPException:
                left_out.append(f"{key}: the code workspace was removed")
                continue
            if work["head"] != desk["revision"]:
                left_out.append(f"{key}: the code changed after it was accepted")
                continue
            old, new = work["base_tree"], work["tree"]
            moved = sorted(p for p in {*old, *new} if old.get(p) != new.get(p))
            content = workspaces.blobs(
                db, room, [t[p] for p in moved for t in (old, new) if p in t]
            )
            for path in moved:
                change(
                    path,
                    content[new[path]] if path in new else None,
                    sha(content[old[path]]) if path in old else None,
                )
            states = db.execute(
                """select profile,state from workspace_checks where room=%s and workspace=%s
                and digest=%s order by created""",
                (room, desk["id"], work["digest"]),
            ).fetchall()
            checks += [
                {"task": key, "command": profile, "state": state, "how": "recorded"}
                for profile, state in states
            ]
        if not any(item["task"] == key for item in checks):
            checks.append(
                {"task": key, "command": None, "state": "unavailable", "how": "none"}
            )
        tasks.append(
            {
                "task": key,
                "title": clean(entry["title"]),
                "revision": entry["revision"],
                "accepted_by": entry["accepted_by"],
                "result": clean(result) if same else None,
                "reviews": entry["reviews"],
            }
        )
    keys = [entry["task"] for entry in record["tasks"]]
    costs = {
        basis: {
            "attempts": count,
            "usd": None if usd is None else str(usd),
            "tokens": int(tokens),
        }
        for basis, count, usd, tokens in db.execute(
            """select basis,count(*),sum(amount_usd),sum(input_tokens+output_tokens)
            from usage_records where room=%s and task=any(%s) and state<>'released'
            group by basis order by basis""",
            (room, keys),
        )
    }
    limitations = [
        "Unknown costs are counted as attempts and have no amount.",
        "Recorded checks ran earlier. Exporting runs nothing.",
    ]
    if any(item["result"] and "SIMULATED" in item["result"] for item in tasks):
        limitations.append("The agents of this mission were scripted simulations.")
    lines = [
        "# " + clean(record["objective"]),
        "",
        f"Accepted by {accepted['by']} on {accepted['at']:%Y-%m-%d %H:%M} UTC.",
        clean(accepted["note"]),
        "",
        "## Results",
    ]
    for item in tasks:
        lines += ["", f"### {item['title']}", item["result"] or "Not available."]
    lines += ["", "## Checks", ""]
    lines += [
        f"- {c['task']}: {c['command'] or 'no check'}: {c['state']} ({c['how']})"
        + (f", {c['on']}" if c.get("on") else "")
        for c in checks
    ]
    lines += ["", "## Left out", "", *([f"- {x}" for x in left_out] or ["- Nothing."])]
    lines += ["", "## Limitations", "", *[f"- {x}" for x in limitations]]
    lines += ["", "Check the package with `python verify.py`.", ""]
    files["SUMMARY.md"] = "\n".join(lines).encode()
    if sum(map(len, files.values())) > LIMIT:
        raise HTTPException(413, "The accepted files are too large for one package.")
    manifest = {
        "format": FORMAT,
        "mission": accepted["mission"],
        "objective": clean(record["objective"]),
        "decision": {"id": str(accepted["decision"]), "digest": accepted["digest"]},
        "tasks": tasks,
        "checks": checks,
        "changes": sorted(changes, key=lambda item: item["path"]),
        "costs": costs,
        "left_out": left_out,
        "limitations": limitations,
        "files": [{"path": p, "sha256": sha(files[p])} for p in sorted(files)],
    }
    files["manifest.json"] = json.dumps(manifest, indent=1, sort_keys=True).encode()
    files["verify.py"] = VERIFY.encode()
    return manifest, files


def pack(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            # A fixed time, so the same content gives the same package.
            archive.writestr(zipfile.ZipInfo(path, (2000, 1, 1, 0, 0, 0)), files[path])
    return output.getvalue()


def routes(access):
    router = APIRouter(prefix="/export")

    @router.get("")
    def preview(authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            manifest, files = build(db, room)
            return {**manifest, "contents": sorted(files)}

    @router.get("/package")
    def package(authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            _, files = build(db, room)
        return Response(
            pack(files),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="costramesh-mission.zip"'
            },
        )

    return router
