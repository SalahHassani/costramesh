"""Server-issued credentials for opt-in protected rooms."""

import hmac
import secrets
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from core.hashing import digest
from security import passkeys

SCHEMA = """
create table if not exists member_keys(
 room bigint, name text, digest bytea not null, expires timestamptz not null,
 primary key(room,name), foreign key(room,name) references assignments(room,name) on delete cascade);
create or replace view task_recipients as
 select a.room,a.name,a.role from assignments a join rooms r on r.id=a.room
 left join member_keys k on k.room=a.room and k.name=a.name
 where r.security='open' or (r.security='key' and a.role<>'observer' and k.expires>now());
"""
Role = Literal["coordinator", "worker", "observer"]
Name = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")


class Create(BaseModel):
    security: Literal["open", "key"] = "open"
    name: str = Field(default="owner", pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    persistent: bool = False
    # What the creator wants to get done: the name of the sandbox and its objective.
    goal: str = Field(default="", max_length=8000)
    # Agents added here may use the shared memory.
    share: bool = False

    @model_validator(mode="after")
    def protected_persistence(self):
        if self.persistent and self.security != "key":
            raise ValueError("Persistent sandboxes require protected access.")
        return self


class Member(BaseModel):
    name: str = Name
    role: Role = "worker"
    human: bool = False
    hours: int = Field(default=24, ge=1, le=168)


class Revoke(BaseModel):
    name: str = Name


READ = {
    "mission.read",
    "outbound.list",
    "grant.request",
    "read",
    "task.read",
    "workspace.read",
    "resource.list",
    "resource.read",
    "plugin.list",
}
WORK = {
    "studio.read",
    "studio.write",
    "code.read",
    "code.write",
    "wake.manage",
    "mission.inbox",
    "mission.work",
    "outbound.request",
    "outbound.execute",
    "post",
    "task.claim",
    "task.accept",
    "task.decline",
    "task.progress",
    "task.submit",
    "task.block",
    "task.resume",
    "task.handoff",
    "task.suggest",
    "resource.share",
    "resource.write",
    "memory.write",
    "tool.invoke",
    "tool.share",
    "github.lookup",
}
MANAGE = {
    "code.review",
    "peer.read",
    "peer.manage",
    "mission.manage",
    "outbound.review",
    "vault.manage",
    "grant.review",
    "task.create",
    "task.offer",
    "task.approve",
    "task.revise",
    "task.cancel",
    "plan",
    "memory.approve",
    "plugin.install",
    "plugin.remove",
    "hosted.run",
    "membership.read",
    "membership.review",
    "key.issue",
    "key.revoke",
}
ALLOWED = {"observer": READ, "worker": READ | WORK, "coordinator": READ | WORK | MANAGE}


def owner_digest(token: str) -> str:
    """The owner token opens everything, so only its digest is stored."""
    return "sha256:" + digest(token).hex()


def is_owner(stored: str | None, token: str) -> bool:
    return bool(token) and hmac.compare_digest(stored or "", owner_digest(token))


def act(db, name):
    """Name who acts in this transaction, for the records that the database writes."""
    db.execute("select set_config('mesh.actor',%s,true)", (name,))


def revoke(db, room, name):
    """End a membership with everything that works on its behalf.

    A new key for the same name must not bring back worker keys that somebody created
    with the old one."""
    passkeys.forget(db, room, name)
    # Nor may it bring back what an agent's owner allowed the person who had the old one.
    db.execute("delete from worker_trust where room=%s and member=%s", (room, name))
    db.execute(
        "delete from connect_codes where room=%s and issuer=%s and used is null",
        (room, name),
    )
    if not db.execute(
        "delete from member_keys where room=%s and name=%s", (room, name)
    ).rowcount:
        return False
    db.execute(
        """update gateway_credentials c set revoked=clock_timestamp() from agents g
        where c.room=%s and c.revoked is null and g.room=c.room and g.id=c.agent
          and (g.owner=%s or c.issuer=%s)""",
        (room, name, name),
    )
    return True


def issue(db, room, member, *, permanent=False, key_digest=None):
    existing = db.execute(
        "select human,role from assignments where room=%s and name=%s",
        (room, member.name),
    ).fetchone()
    if existing and existing != (member.human, member.role):
        raise HTTPException(
            409, "Choose a new name or keep the original role and type."
        )
    db.execute(
        """insert into assignments(room,name,human,role,powers,capabilities)
 values(%s,%s,%s,%s,%s,'{}') on conflict do nothing""",
        (room, member.name, member.human, member.role, sorted(ALLOWED[member.role])),
    )
    db.execute("delete from invitations where room=%s and name=%s", (room, member.name))
    db.execute(
        "delete from file_requests where room=%s and applicant=%s", (room, member.name)
    )
    db.execute(
        "delete from outbound_requests where room=%s and applicant=%s",
        (room, member.name),
    )
    db.execute(
        "delete from reader_jobs where room=%s and (reader=%s or mission in (select id from missions where room=%s and owner=%s))",
        (room, member.name, room, member.name),
    )
    db.execute(
        "update outbound_requests set state='cancelled' where room=%s and reviewer=%s and state='approved'",
        (room, member.name),
    )
    db.execute("delete from peer_links where room=%s and actor=%s", (room, member.name))
    db.execute(
        "delete from wake_subscriptions where room=%s and name=%s", (room, member.name)
    )
    db.execute(
        "delete from code_leases where room=%s and actor=%s", (room, member.name)
    )
    db.execute("delete from profiles where room=%s and name=%s", (room, member.name))
    db.execute(
        "update agents set heartbeat=null where room=%s and worker=%s",
        (room, member.name),
    )
    key = None if key_digest is not None else "cm_" + secrets.token_urlsafe(32)
    if key is not None:
        key_digest = digest(key)
    expires = db.execute(
        """insert into member_keys(room,name,digest,expires)
 select id,%s,%s,least(expires,case when %s then 'infinity'::timestamptz
        else now()+%s*interval '1 hour' end) from rooms where id=%s
 on conflict(room,name) do update set digest=excluded.digest,expires=excluded.expires
 returning nullif(expires,'infinity'::timestamptz)""",
        (member.name, key_digest, permanent, member.hours, room),
    ).fetchone()[0]
    return {"name": member.name, "api_key": key, "expires": expires}


class Authenticator:
    def accept(self, actor):
        return True

    def valid(self, db, room, security, j):
        if security == "open":
            return not j.key_digest
        if security != "key" or not j.key_digest:
            return False
        row = db.execute(
            """select k.digest from member_keys k join assignments a using(room,name)
  where k.room=%s and k.name=%s and a.human=%s and k.expires>now()""",
            (room, j.name, j.human),
        ).fetchone()
        if row and secrets.compare_digest(row[0], j.key_digest):
            return True
        return j.human and passkeys.session_valid(db, room, j.name, j.key_digest)


class PolicyEngine:
    def check(self, actor, action, target):
        if isinstance(actor, tuple) and len(actor) == 4 and actor[3] == "key":
            return action in actor[1] and action in ALLOWED.get(actor[2], set())
        return True


def protected(db, room):
    if not db.execute(
        "select 1 from rooms where id=%s and security='key'", (room,)
    ).fetchone():
        raise HTTPException(403, "Use a protected room for coding work.")
