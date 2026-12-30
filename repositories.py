"""Commits that workers return from their owner's Git repository.

The server keeps what a person reviews: the commit ids, their subjects and the diff. It
never receives the repository address with a password, or any Git credential.
"""

from typing import Annotated

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

import redaction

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
    subject: str = Field(max_length=300)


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
    values["diff"] = redaction.redact(values["diff"].replace("\0", ""))
    db.execute(
        f"""insert into task_changes(room,run,{",".join(FIELDS)})
        values(%s,%s,{",".join(["%s"] * len(FIELDS))})
        on conflict(room,run) do update set {",".join(f"{name}=excluded.{name}" for name in FIELDS)},
        updated=clock_timestamp()""",
        (
            room,
            run,
            *(
                Jsonb(values[name]) if isinstance(values[name], list) else values[name]
                for name in FIELDS
            ),
        ),
    )


def load(db, room, run):
    row = db.execute(
        f"select {','.join(FIELDS)} from task_changes where room=%s and run=%s",
        (room, run),
    ).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def summary(db, room, run):
    """What a submission says about the commits. The diff stays in its own record."""
    held = load(db, room, run)
    if not held:
        return None
    return {key: value for key, value in held.items() if key != "diff"}
