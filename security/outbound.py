"""One approval authorizes exactly one stored request before its deadline."""

import logging
from typing import Literal
from uuid import uuid4

import httpx
import psycopg
from fastapi import APIRouter, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from security.access_control import act
from security.plugins import (
    Hosted,
    Repository,
    installed,
    lookup_repo,
    owner,
    run_hosted,
)
from security.vault import SecretStore

LOG = logging.getLogger(__name__)
SCHEMA = """
create table if not exists outbound_requests(
 id text primary key, room bigint, plugin text, applicant text, params jsonb, reason text,
 state text default 'pending', created timestamptz default now(), expires timestamptz default now()+interval '15 minutes',
 foreign key(room,plugin) references installations on delete cascade,
 foreign key(room,applicant) references member_keys on delete cascade);
alter table outbound_requests add column if not exists reviewer text;
alter table outbound_requests add column if not exists approved_params jsonb;
alter table outbound_requests add column if not exists outcome text;
alter table outbound_requests add column if not exists problem text;
alter table outbound_requests add column if not exists external_id text;
create index if not exists outbound_room on outbound_requests(room,created desc);
update assignments a set powers=array_append(a.powers,'outbound.list') from rooms r
 where a.room=r.id and r.security='key' and not ('outbound.list'=any(a.powers));
update assignments a set powers=array_append(a.powers,'outbound.request') from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('outbound.request'=any(a.powers));
update assignments a set powers=array_append(a.powers,'outbound.execute') from rooms r
 where a.room=r.id and r.security='key' and a.role<>'observer' and not ('outbound.execute'=any(a.powers));
update assignments a set powers=array_append(a.powers,'outbound.review') from rooms r
 where a.room=r.id and r.security='key' and a.role='coordinator' and not ('outbound.review'=any(a.powers));
update assignments a set powers=array_append(a.powers,'vault.manage') from rooms r
 where a.room=r.id and r.security='key' and a.role='coordinator' and not ('vault.manage'=any(a.powers));
"""


class Request(BaseModel):
    model_config = {"extra": "forbid"}
    params: Hosted | Repository
    reason: str = Field(max_length=400, pattern=r"\S")


class Review(BaseModel):
    decision: Literal["approve", "decline", "cancel"]


def protected(db, room):
    if not db.execute(
        "select 1 from rooms where id=%s and security='key'", (room,)
    ).fetchone():
        raise HTTPException(403, "Protected rooms only.")


def turned_away(problem):
    """Whether the request surely had no effect: it was refused or never arrived. An error
    of the server or a gateway (5xx) can come after the work was done."""
    if isinstance(problem, httpx.HTTPStatusError):
        return problem.response.status_code < 500
    return isinstance(problem, (httpx.ConnectError, httpx.ConnectTimeout))


def routes(access, audit, secrets: SecretStore, connect):
    router = APIRouter()

    @router.put("/vault/hosted")
    def save(
        authorization: str = Header(),
        x_owner: str = Header(default=""),
        x_provider_key: str = Header(),
    ):
        with access(authorization, "vault.manage") as (db, room, actor):
            protected(db, room)
            owner(db, room, x_owner)
            installed(db, room, "hosted")
            secrets.save(db, room, x_provider_key)
            db.execute(
                "update outbound_requests set state='cancelled' where room=%s and plugin='hosted' and state in ('pending','approved')",
                (room,),
            )
            audit.write(db, room, actor, "vault.save")
            return {"saved": True}

    @router.delete("/vault/hosted")
    def forget(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "vault.manage") as (db, room, actor):
            protected(db, room)
            owner(db, room, x_owner)
            db.execute(
                "delete from credentials where room=%s and plugin='hosted'", (room,)
            )
            db.execute(
                "update outbound_requests set state='cancelled' where room=%s and plugin='hosted' and state in ('pending','approved')",
                (room,),
            )
            audit.write(db, room, actor, "vault.delete")
            return {"saved": False}

    @router.get("/outbound")
    def queue(authorization: str = Header(), x_owner: str = Header(default="")):
        with access(authorization, "outbound.list") as (db, room, actor):
            protected(db, room)
            if x_owner:
                owner(db, room, x_owner)
            rows = db.execute(
                """select q.id,q.plugin,q.applicant,q.params,q.reason,
     case when q.expires<=now() and q.state in ('pending','approved') then 'expired' else q.state end, q.expires,
     q.outcome,q.problem,q.external_id
     from outbound_requests q where room=%s and (applicant=%s or %s)
     order by created desc limit 100""",
                (room, actor, bool(x_owner)),
            )
            saved = bool(
                db.execute(
                    "select 1 from credentials where room=%s", (room,)
                ).fetchone()
            )
            return {
                "saved": saved,
                "requests": [
                    {
                        "id": i,
                        "plugin": p,
                        "applicant": a,
                        "params": d,
                        "reason": r,
                        "state": s,
                        "expires": e,
                        # A used request without an outcome was cut off: nobody knows.
                        "outcome": outcome or ("unknown" if s == "used" else None),
                        "problem": problem,
                        "external_id": external,
                    }
                    for i, p, a, d, r, s, e, outcome, problem, external in rows
                ],
            }

    @router.post("/outbound")
    def submit(body: Request, authorization: str = Header()):
        plugin = "hosted" if isinstance(body.params, Hosted) else "github"
        with access(authorization, "outbound.request") as (db, room, actor):
            protected(db, room)
            installed(db, room, plugin)
            if (
                plugin == "hosted"
                and not db.execute(
                    "select 1 from credentials where room=%s", (room,)
                ).fetchone()
            ):
                raise HTTPException(409, "Owner must save a provider key first.")
            # The same question waits only once, so it cannot get two answers.
            waiting = db.execute(
                """select id from outbound_requests where room=%s and applicant=%s
                and plugin=%s and params=%s and state='pending' and expires>clock_timestamp()""",
                (room, actor, plugin, Jsonb(body.params.model_dump())),
            ).fetchone()
            if waiting:
                return {"id": waiting[0], "state": "pending"}
            rid = uuid4().hex
            db.execute(
                """insert into outbound_requests(id,room,plugin,applicant,params,reason,expires)
   select %s,room,%s,name,%s,%s,least(expires,now()+interval '15 minutes') from member_keys where room=%s and name=%s""",
                (
                    rid,
                    plugin,
                    Jsonb(body.params.model_dump()),
                    body.reason,
                    room,
                    actor,
                ),
            )
            return {"id": rid, "state": "pending"}

    @router.post("/outbound/{rid}/review")
    def review(
        rid: str,
        body: Review,
        authorization: str = Header(),
        x_owner: str = Header(default=""),
    ):
        with access(authorization, "outbound.review") as (db, room, actor):
            protected(db, room)
            owner(db, room, x_owner)
            expected = "approved" if body.decision == "cancel" else "pending"
            state = {
                "approve": "approved",
                "decline": "declined",
                "cancel": "cancelled",
            }[body.decision]
            if not db.execute(
                """update outbound_requests set state=%s,reviewer=%s,
                 approved_params=jsonb_build_array(plugin,params,applicant)
                 where id=%s and room=%s and state=%s and applicant<>%s and expires>clock_timestamp()""",
                (state, actor, rid, room, expected, actor),
            ).rowcount:
                raise HTTPException(409, "Request is unavailable or already decided.")
            audit.write(db, room, actor, "outbound." + state + " " + rid)
            return {"state": state}

    @router.post("/outbound/{rid}/execute")
    def execute(rid: str, authorization: str = Header()):
        with access(authorization, "outbound.execute") as (db, room, actor):
            protected(db, room)
            row = db.execute(
                """update outbound_requests q set state='used' where id=%s and room=%s and applicant=%s
                and expires>clock_timestamp() and state='approved'
                and approved_params=jsonb_build_array(plugin,params,applicant)
                and exists(select 1 from member_keys k join assignments a using(room,name)
                   where k.room=q.room and k.name=q.reviewer and a.human
                   and a.role='coordinator' and k.expires>clock_timestamp())
                returning plugin,params""",
                (rid, room, actor),
            ).fetchone()
            if not row:
                raise HTTPException(409, "A current approval is required.")
            plugin, params = row
            installed(db, room, plugin)
            if plugin == "hosted":
                key = secrets.get(db, room)
                audit.write(db, room, actor, "vault.read.hosted " + rid)
            audit.write(db, room, actor, "outbound.used " + rid)
        # Commit before outbound I/O. A failed call consumes its approval.
        try:
            if plugin == "github":
                result = lookup_repo(Repository.model_validate(params))
            else:
                result = run_hosted(Hosted.model_validate(params), key)
        except HTTPException as error:
            # Where the request may have arrived, it may also have been charged.
            unknown = plugin == "hosted" and not turned_away(error.__cause__)
            outcome = "unknown" if unknown else "failed"
            record(room, rid, actor, outcome, str(error.detail))
            raise
        record(room, rid, actor, "succeeded", external=str(result.get("id") or ""))
        return result

    def record(room, rid, actor, outcome, problem=None, external=""):
        """Keep the outcome. The request was made, so this asks for no right again, and a
        failure here must not hide an answer that may have been paid for."""
        try:
            with connect() as db:
                act(db, actor)
                db.execute(
                    """update outbound_requests set outcome=%s,problem=%s,external_id=%s
                    where id=%s and room=%s and applicant=%s and state='used'""",
                    (outcome, problem, external[:200] or None, rid, room, actor),
                )
        except psycopg.Error as error:
            LOG.error("An outcome was not recorded: %s", type(error).__name__)

    return router
