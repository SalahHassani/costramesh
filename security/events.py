"""Records of security decisions that nobody can edit, and the checks in front of the API.

The database writes the records of keys and permissions itself. A new route can therefore
not forget them, and no value of a key can get into them.
"""

import hmac
import logging
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, Query

from security import websocket_access
from security.access_control import protected

LOG = logging.getLogger("costramesh.security")
# What is watched: table, the field that names the subject, and the names for a new, a
# changed and a removed row. A dash records nothing.
WATCHED = (
    ("member_keys", "name", "member.key_issued", "member.key_replaced", "member.key_revoked"),
    ("gateway_credentials", "agent", "worker.key_issued", "worker.key_revoked", "-"),
    ("credentials", "plugin", "provider.key_saved", "provider.key_saved", "provider.key_removed"),
    ("agent_credentials", "agent", "provider.key_saved", "provider.key_saved", "provider.key_removed"),
    ("tool_grants", "tool", "tool.granted", "tool.granted", "tool.revoked"),
    ("installations", "plugin", "plugin.installed", "plugin.installed", "plugin.removed"),
    ("invitations", "name", "invitation.created", "invitation.created", "-"),
    ("sandbox_invites", "", "membership.code_created", "membership.code_created", "-"),
    ("peer_links", "actor", "peer.linked", "-", "peer.unlinked"),
)  # fmt: skip
# Changes that are no news, such as the time of the last use.
ONLY = {
    "member_keys": "old.digest is distinct from new.digest",
    "gateway_credentials": "old.revoked is null and new.revoked is not null",
}
SCHEMA = """
create function append_only() returns trigger language plpgsql as $$ begin
 -- Rows leave only together with their sandbox, which is gone by the time this runs.
 if tg_op='DELETE' and not exists(select 1 from rooms where id=old.room) then return old; end if;
 raise exception 'Records in % cannot be changed.', tg_table_name using errcode='42501';
end $$;
create table security_events(
 id bigint generated always as identity primary key,
 room bigint not null references rooms on delete cascade,
 at timestamptz not null default clock_timestamp(), kind text not null,
 actor text not null, subject text not null default '',
 refused boolean not null default false);
create index security_event_room on security_events(room,id);
create trigger append_only before update or delete on security_events
 for each row execute function append_only();
create trigger append_only before update or delete on audit
 for each row execute function append_only();
create function security_record() returns trigger language plpgsql as $$
declare
 item jsonb := case when tg_op='DELETE' then to_jsonb(old) else to_jsonb(new) end;
 kind text := tg_argv[case tg_op when 'INSERT' then 1 when 'UPDATE' then 2 else 3 end];
begin
 insert into security_events(room,kind,actor,subject)
  select r.id,kind,coalesce(nullif(current_setting('mesh.actor',true),''),'system'),
   coalesce(item->>tg_argv[0],'') from rooms r where r.id=(item->>'room')::bigint;
 return null;
end $$;
-- The owner token opens everything, so a copy of the database must not contain it.
update rooms set owner='sha256:'||encode(sha256(convert_to(owner,'UTF8')),'hex')
 where owner is not null and owner not like 'sha256:%';
"""


def triggers():
    """One trigger for each kind of change, because a condition fits only one of them."""
    for table, subject, *kinds in WATCHED:
        for operation, kind in zip(("insert", "update", "delete"), kinds, strict=True):
            if kind == "-":
                continue
            when = ONLY.get(table) if operation == "update" else None
            yield f"""create trigger security_{operation} after {operation} on {table}
              for each row {f"when ({when})" if when else ""}
              execute function security_record('{subject}','{kinds[0]}','{kinds[1]}','{kinds[2]}')"""


def migrate(db):
    db.execute(SCHEMA)
    for statement in triggers():
        db.execute(statement)


FLOOD = 20


def refused(connect, room, actor, action):
    """Write a refusal down after its transaction ended. A flood adds no more rows."""
    LOG.warning("refused action=%s sandbox=%s", action, room)
    try:
        with connect() as db:
            db.execute(
                """insert into security_events(room,kind,actor,subject,refused)
                select r.id,'access.refused',%(actor)s,%(action)s,true from rooms r
                where r.id=%(room)s and (select count(*) from (select 1 from security_events e
                  where e.room=r.id and e.refused
                    and e.at>clock_timestamp()-interval '1 minute'
                  order by e.id desc limit %(most)s) recent)<%(most)s""",
                {"room": room, "actor": actor, "action": action, "most": FLOOD},
            )
    except psycopg.Error as error:
        LOG.error("A refusal was not recorded: %s", type(error).__name__)


def may_create(code):
    """Whether this visitor may create sandboxes. Without a code everybody may."""
    needed = os.getenv("MESH_CREATION_CODE", "")
    return not needed or hmac.compare_digest(needed.encode(), code.encode())


# Everything comes from this server. The office has inline styles in a few elements, but
# no inline script, so text that slips into a page cannot run.
CONTENT_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
PAGE_HEADERS = {
    "Content-Security-Policy": CONTENT_POLICY,
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def foreign(request):
    """A browser on another site wants to change something. Programs send no origin."""
    return request.method not in ("GET", "HEAD", "OPTIONS") and not (
        websocket_access.allowed(
            request,
            websocket_access.configured_origins(os.getenv("MESH_BROWSER_ORIGINS", "")),
        )
    )


def events(
    db, room, before=None, only_refused=False, limit=100
) -> list[dict[str, Any]]:
    names = ("id", "at", "kind", "actor", "subject", "refused")
    return [
        dict(zip(names, row, strict=True))
        for row in db.execute(
            """select id,at,kind,actor,subject,refused from security_events
            where room=%s and (%s::bigint is null or id<%s) and (refused or not %s)
            order by id desc limit %s""",
            (room, before, before, only_refused, limit),
        )
    ]


def routes(access):
    router = APIRouter(prefix="/security")

    @router.get("/events")
    def listing(
        authorization: str = Header(),
        before: int | None = Query(default=None, ge=1, lt=2**63),
        refused: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
    ):
        """Keys, permissions and refusals of this sandbox, newest first."""
        with access(authorization, "mission.observe") as (db, room, _):
            protected(db, room)
            return events(db, room, before, refused, limit)

    return router
