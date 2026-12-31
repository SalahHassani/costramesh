"""Commits that workers return from their owner's Git repository.

The server keeps what a person reviews: the commit ids, their subjects and the diff. It
never receives the repository address with a password, or any Git credential.
"""

from typing import Annotated

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from core import redaction
from core.work_records import event

SCHEMA = """
create table task_changes(
 room bigint not null, run uuid not null, repository text not null, branch text not null,
 base text not null, head text not null, commits jsonb not null, files jsonb not null,
 conflicts jsonb not null, diff text not null, truncated boolean not null,
 updated timestamptz not null default clock_timestamp(), primary key(room,run),
 foreign key(room,run) references agent_runs(room,id) on delete cascade);
"""

Sha = Annotated[str, Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]
Path = Annotated[str, Field(min_length=1, max_length=4096)]
PULLS = """
alter table task_changes add redacted boolean not null default false,
 add pull_url text, add pull_error text;
"""

DIFF = 420 * 1024
FIELDS = (
    "repository",
    "branch",
    "base",
    "head",
    "commits",
    "files",
    "conflicts",
    "diff",
    "truncated",
)


class Commit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha: Sha
    author: str = Field(max_length=200)
    date: str = Field(max_length=40)
    title: str = Field(max_length=300)


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A name such as host/owner/project. An address with a user name is refused.
    repository: str = Field(min_length=1, max_length=200, pattern=r"^[^@]+$")
    branch: str = Field(max_length=100, pattern=r"^costramesh/[A-Za-z0-9_-]+$")
    base: Sha
    head: Sha
    commits: list[Commit] = Field(min_length=1, max_length=100)
    files: list[Path] = Field(max_length=500)
    conflicts: list[Path] = Field(max_length=100)
    diff: str = Field(max_length=DIFF)
    truncated: bool


def save(db, room, run, body):
    values = body.model_dump()
    plain = values["diff"].replace("\0", "")
    values["diff"] = redaction.redact(plain)
    hidden = values["diff"] != plain
    db.execute(
        f"""insert into task_changes(room,run,{",".join(FIELDS)},redacted)
        values(%s,%s,{",".join(["%s"] * len(FIELDS))},%s)
        on conflict(room,run) do update set {",".join(f"{name}=excluded.{name}" for name in FIELDS)},
        redacted=excluded.redacted,updated=clock_timestamp()""",
        (
            room,
            run,
            *(
                Jsonb(values[name]) if isinstance(values[name], list) else values[name]
                for name in FIELDS
            ),
            hidden,
        ),
    )


def load(db, room, run):
    row = db.execute(
        f"select {','.join(FIELDS)},redacted,pull_url,pull_error from task_changes where room=%s and run=%s",
        (room, run),
    ).fetchone()
    names = (*FIELDS, "redacted", "pull_url", "pull_error")
    return dict(zip(names, row)) if row else None


def summary(db, room, run):
    """What a submission says about the commits. The diff stays in its own record."""
    held = load(db, room, run)
    if not held:
        return None
    return {key: held[key] for key in FIELDS if key != "diff"}


# Only a result that a person of the sandbox accepted, and that no later run replaced. A
# diff that was cut was neither read whole nor searched for credentials.
ACCEPTED = """from task_changes c
 join agent_runs r on r.room=c.room and r.id=c.run and r.state='completed'
 join work_tasks w on w.room=r.room and w.key=r.task and w.status='completed'
  and w.accepted=r.checkpoint->>'reviewer'
 join assignments p on p.room=w.room and p.name=w.accepted and p.human
 where c.room=%s and r.agent=%s and c.pull_url is null
  and not c.redacted and not c.truncated
  and r.checkpoint->'submission'->'changes'->>'head'=c.head
  and not exists(select 1 from agent_runs n where n.room=r.room and n.task=r.task
   and n.created>r.created)"""


def waiting(db, room, agent):
    """Accepted changes that have no pull request yet, with the text for one."""
    found = db.execute(
        f"""select c.run,c.head,c.base,c.branch,c.repository,r.task,
        r.checkpoint,w.body->>'title',w.accepted,a.name {ACCEPTED.replace(" join assignments p", " join agents a on a.room=r.room and a.id=r.agent join assignments p")}
        order by r.created limit 10""",
        (room, agent),
    ).fetchall()
    result = []
    for run, head, base, branch, repository, task, held, title, by, name in found:
        result.append(
            {
                "run": str(run),
                "head": head,
                "base": base,
                "branch": branch,
                "repository": repository,
                "title": redaction.redact(f"{task}: {title}")[:200],
                "body": redaction.redact(describe(db, room, run, task, name, by, held)),
            }
        )
    return result


def describe(db, room, run, task, agent, accepted_by, checkpoint):
    """The evidence a pull request carries. It says plainly what was not checked."""
    submission = checkpoint.get("submission", {})
    reviews = db.execute(
        """select a.name,v.verdict,v.confidence from agent_reviews v
        join agents a on a.room=v.room and a.id=v.reviewer
        where v.room=%s and v.subject_run=%s and v.verdict is not null order by a.name""",
        (room, run),
    ).fetchall()
    tokens, cost, unknown, attempts = db.execute(
        """select coalesce(sum(input_tokens+cached_input_tokens+output_tokens),0),
        sum(amount_usd),coalesce(bool_or(basis='unknown'),false),count(*)
        from usage_records where room=%s and run=%s""",
        (room, run),
    ).fetchone()
    spent = (
        "unknown" if cost is None else f"${cost:.4f}" + (" or more" if unknown else "")
    )
    checks = checkpoint.get("artifact_checks") or []
    lines = [
        submission.get("summary", "")[:2000],
        "",
        "## Task",
        f"- Task `{task}`, run `{run}`, by the agent {agent}",
        "- Task receipt: {receipt}",
        "",
        "## Review",
        f"- Accepted by {accepted_by}",
        *(
            f"- Reviewed by the agent {name}: {verdict}, {confidence} confidence"
            for name, verdict, confidence in reviews
        ),
        *([] if reviews else ["- No other agent reviewed it."]),
        "",
        "## Tests",
        *(
            f"- {item.get('name', item.get('kind', 'check'))}: {item.get('state', 'recorded')}"
            for item in checks
        ),
        *([] if checks else ["- CostraMesh ran no automated checks on this change."]),
        f"- The agent says it could not check: {submission.get('limitations') or 'nothing named'}"[
            :2000
        ],
        "",
        "## Cost",
        f"- {tokens} tokens in {attempts} attempt(s), cost {spent}",
    ]
    return "\n".join(lines)[:20_000]


def report(db, room, agent, run, url, error):
    """Record what the worker did. Only an accepted change takes a report."""
    found = db.execute(
        f"select r.task,c.head {ACCEPTED} and c.run=%s", (room, agent, run)
    ).fetchone()
    if not found:
        return False
    db.execute(
        "update task_changes set pull_url=%s,pull_error=%s where room=%s and run=%s",
        (url or None, redaction.redact(error) or None, room, run),
    )
    if url:
        event(
            db,
            room,
            found[0],
            f"agent:{agent}",
            "agent.change.published",
            run=str(run),
            head=found[1],
            url=url,
        )
    return True
