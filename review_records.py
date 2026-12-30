"""The reviews of a result, as they are read by everything that judges it."""

import hashlib
import json


def delivery(submission):
    return {
        name: submission[name]
        for name in ("artifacts", "workspace")
        if submission.get(name)
    }


def digest(claim, evidence, delivered=None):
    """Names exactly what a review is about, with the files and code when there are some."""
    parts = [claim, evidence, *([delivered] if delivered else [])]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def submitted(submission):
    return digest(submission["summary"], submission["evidence"], delivery(submission))


def explicit(review):
    """A reviewer who supports a result must have checked something and found no problem."""
    if review["checks"] is None:
        return True  # From before reviewers were asked for this.
    results = {
        item["result"]
        for item in review["checks"]
        if item["result"] != "met" or item["how"].strip()
    }
    return "met" in results and "not_met" not in results


def reviews(db, room, run=None):
    found = [
        {
            "id": row[0],
            "run": row[1],
            "author": row[2],
            "reviewer": row[3],
            "requester": row[4],
            "task": row[5],
            "claim": row[6],
            "evidence": row[7],
            "verdict": row[8],
            "confidence": row[9],
            "findings": row[10],
            "disagreements": row[11],
            "resolution": row[12],
            "resolver": row[13],
            "note": row[14],
            "same_owner": row[15],
            "current": row[16] is None
            or row[4].startswith("agent:")
            # Reviews from before M58 name the text only.
            or row[17]
            in (submitted(row[16]), digest(row[16]["summary"], row[16]["evidence"])),
            "exact": bool(row[16]) and row[17] == submitted(row[16]),
            "checks": row[18],
            "limitations": row[19],
            "requirements": row[20] or [],
            "other_model": row[21],
        }
        for row in db.execute(
            """select v.id,v.subject_run,v.author,v.reviewer,v.requester,v.task,v.claim,v.evidence,
                v.verdict,v.confidence,v.findings,v.disagreements,v.resolution,v.resolver,v.note,
                a.owner=b.owner,r.checkpoint->'submission',v.subject_digest,
                v.checks,v.limitations,v.requirements,
                (a.config->>'provider',a.config->>'tool',a.config->>'model') is distinct from
                (b.config->>'provider',b.config->>'tool',b.config->>'model')
            from agent_reviews v join agent_runs r on r.room=v.room and r.id=v.subject_run
            join agents a on a.room=v.room and a.id=v.author
            join agents b on b.room=v.room and b.id=v.reviewer
            where v.room=%s and (%s::uuid is null or v.subject_run=%s)
            order by v.created desc,v.id limit 100""",
            (room, run, run),
        )
    ]
    return [
        {**item, "explicit": bool(item["verdict"]) and explicit(item)} for item in found
    ]


def supporters(found, other_model=False):
    """Different agents that checked exactly what was submitted, and support it."""
    return {
        item["reviewer"]
        for item in found
        if item["exact"]
        and (item["other_model"] or not other_model)
        and (
            (item["verdict"] == "supports" and item["explicit"])
            or item["resolution"] == "overruled"
        )
    }


def contradicts(review):
    """The verdict supports the result, and the same reviewer found a requirement not met."""
    return any(item["result"] == "not_met" for item in review["checks"] or [])
