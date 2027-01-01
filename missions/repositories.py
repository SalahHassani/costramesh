"""Commits that workers return from their owner's Git repository.

The server keeps what a person reviews: the commit ids, their subjects and the diff. It
never receives the repository address with a password, or any Git credential.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from core import redaction
from core.work_records import event, people_only
from security import passkeys
from security.access_control import protected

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

# Accepting a result and sending it to GitHub are two decisions.
CONFIRM = """
alter table task_changes add publish_state text check(publish_state in ('approved','declined')),
 add publish_by text, add publish_attempts integer not null default 0;
"""

# Where an approved change goes: a pull request, or the owner's folder.
PLACE = """
alter table task_changes add publish_to text
  check(publish_to in ('pull','branch','main'));
"""
# What a worker says it can do, and the places that this opens.
PLACES = {"repository.publish": ("pull",), "repository.save": ("branch", "main")}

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
        f"""select {",".join(FIELDS)},redacted,pull_url,pull_error,publish_state,publish_by
        from task_changes where room=%s and run=%s""",
        (room, run),
    ).fetchone()
    names = (
        *FIELDS,
        "redacted",
        "pull_url",
        "pull_error",
        "publish_state",
        "publish_by",
    )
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


# An approval lasts as long as the person who gave it may still give it.
STANDS = """exists(select 1 from member_keys k join assignments q using(room,name)
 where k.room=c.room and k.name=c.publish_by and q.human and q.role='coordinator'
 and k.expires>clock_timestamp())"""
OPEN = f"(c.publish_state is null or c.publish_state='approved' and not {STANDS})"


def waiting(db, room, agent):
    """Changes that a person asked to publish, with the text for the pull request."""
    found = db.execute(
        f"""select c.run,c.head,c.base,c.branch,c.repository,r.task,
        r.checkpoint,w.body->>'title',w.accepted,a.name,c.publish_by,c.publish_attempts,
        c.publish_to
        {ACCEPTED.replace(" join assignments p", " join agents a on a.room=r.room and a.id=r.agent join assignments p")}
        and c.publish_state='approved' and {STANDS} order by r.created limit 10""",
        (room, agent),
    ).fetchall()
    result = []
    for (
        run,
        head,
        base,
        branch,
        repository,
        task,
        held,
        title,
        by,
        name,
        approver,
        attempt,
        place,
    ) in found:
        result.append(
            {
                "run": str(run),
                "head": head,
                "base": base,
                "branch": branch,
                "repository": repository,
                "title": redaction.redact(f"{task}: {title}")[:200],
                "body": redaction.redact(describe(db, room, run, task, name, by, held)),
                # Who made it, who accepted it and who let it leave, for the commit.
                "trailers": redaction.redact(
                    f"Agent: {name}\nAccepted-by: {by}\nPublication-approved-by: {approver}"
                ),
                "attempt": attempt,
                "to": place or "pull",
            }
        )
    return result


def publishable(db, room):
    """Accepted changes that wait for a person to say whether they go to GitHub.

    One that failed comes back here: a retry is always somebody's decision. Only changes of
    an agent whose worker can open pull requests are offered.
    """
    return db.execute(
        f"""select c.run,c.head,c.repository,c.branch,r.task,w.body->>'title',w.accepted,
        a.name,c.pull_error,cardinality(array(select 1 from jsonb_array_elements(c.conflicts))),
        c.updated,(select jsonb_agg(g.details->'capabilities') from gateway_workers g
          where g.room=c.room and g.agent=r.agent)
        {ACCEPTED.replace("c.room=%s and r.agent=%s", "c.room=%s").replace(" join assignments p", " join agents a on a.room=r.room and a.id=r.agent join assignments p")}
        and {OPEN} and exists(select 1 from gateway_workers g
          where g.room=c.room and g.agent=r.agent
          and g.details->'capabilities' ?| array['repository.publish','repository.save'])
        order by r.created limit 50""",
        (room,),
    ).fetchall()


def places(capabilities):
    """Where the workers of an agent can put a change, from what each of them can do."""
    have = {name for one in capabilities or [] for name in one or []}
    return [place for name, found in PLACES.items() if name in have for place in found]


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
    """Record what the worker did. Only a change that a person asked to publish takes it.

    A pull request that exists is recorded also when the approval or the task changed while
    it was being opened. Otherwise the sandbox would say that nothing left.
    """
    found = db.execute(
        """select r.task,c.head from task_changes c
        join agent_runs r on r.room=c.room and r.id=c.run
        where c.room=%s and r.agent=%s and c.run=%s and c.pull_url is null
        and (c.publish_state='approved' or %s and c.publish_attempts>0) for update of c""",
        (room, agent, run, bool(url)),
    ).fetchone()
    if not found:
        return False
    if not url:
        # The approval is used up, so nothing is tried again until a person asks.
        error = redaction.redact(error) or "No address came back."
    db.execute(
        """update task_changes set pull_url=%s,pull_error=%s,
        publish_state=case when %s then 'approved' end where room=%s and run=%s""",
        (url or None, None if url else error, bool(url), room, run),
    )
    event(
        db,
        room,
        found[0],
        f"agent:{agent}",
        "agent.change.published" if url else "agent.change.publish_failed",
        run=str(run),
        head=found[1],
        **({"url": url} if url else {"reason": error}),
    )
    return True


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["publish", "decline", "withdraw"]
    # A pull request, a new branch in the owner's folder, or its main branch.
    to: Literal["pull", "branch", "main"] | None = None
    # The commit that was read. A later one needs a new decision.
    head: Sha


def decide(db, room, run, actor, body):
    """One person's word on whether one accepted commit leaves this sandbox."""
    if body.decision == "withdraw":
        return withdraw(db, room, run, actor, body.head)
    found = db.execute(
        f"""select r.task,c.head {ACCEPTED.replace("c.room=%s and r.agent=%s", "c.room=%s")}
        and c.run=%s and {OPEN} for update of c""",
        (room, run),
    ).fetchone()
    if not found or found[1] != body.head:
        raise HTTPException(409, "This change is no longer waiting to be published.")
    publish = body.decision == "publish"
    (capable,) = db.execute(
        """select jsonb_agg(g.details->'capabilities') from gateway_workers g
        join agent_runs r on r.room=g.room and r.agent=g.agent
        where r.room=%s and r.id=%s""",
        (room, run),
    ).fetchone()
    offered = places(capable)
    place = body.to or (offered[0] if offered else "pull")
    if publish and place not in offered:
        raise HTTPException(409, "The worker that holds this cannot put it there.")
    db.execute(
        """update task_changes set publish_to=%s where room=%s and run=%s""",
        (place, room, run),
    )
    db.execute(
        """update task_changes set publish_state=%s,publish_by=%s,pull_error=null,
        publish_attempts=publish_attempts+%s where room=%s and run=%s""",
        ("approved" if publish else "declined", actor, int(publish), room, run),
    )
    event(
        db,
        room,
        found[0],
        actor,
        "agent.change.publish_approved" if publish else "agent.change.publish_declined",
        run=str(run),
        head=body.head,
    )
    return {"state": "approved" if publish else "declined"}


def withdraw(db, room, run, actor, head):
    """Take back an approval that no worker has used. The change waits in Review again."""
    found = db.execute(
        """update task_changes c set publish_state=null from agent_runs r
        where r.room=c.room and r.id=c.run and c.room=%s and c.run=%s and c.head=%s
        and c.publish_state='approved' and c.pull_url is null returning r.task""",
        (room, run, head),
    ).fetchone()
    if not found:
        raise HTTPException(409, "No approval of this change can be taken back.")
    kind = "agent.change.publish_withdrawn"
    event(db, room, found[0], actor, kind, run=str(run), head=head)
    return {"state": None}


def routes(access):
    router = APIRouter(prefix="/repository")

    @router.post("/changes/{run}")
    def decided(run: UUID, body: Decision, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            # It writes to a repository in the owner's name. Stopping that is never hard.
            if body.decision == "publish":
                passkeys.require_here(db, room, actor, authorization)
            return decide(db, room, run, actor, body)

    return router
