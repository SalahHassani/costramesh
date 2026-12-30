"""The database account that the server works as, which cannot rewrite the audit records."""

import logging

import psycopg
from psycopg.conninfo import make_conninfo

APP = "costramesh_app"
LOG = logging.getLogger("costramesh.roles")


SCHEMA = """
create function mesh_remove_expired() returns void
language plpgsql security definer set search_path=public,pg_temp as $$ begin
  set constraints all deferred;
  delete from rooms where expires<=now();
  set constraints all immediate;
end $$;
-- Closing needs the digest of the owner key, which the server has just checked.
create function mesh_close_room(target bigint, holder text) returns boolean
language plpgsql security definer set search_path=public,pg_temp as $$ begin
  set constraints all deferred;
  delete from rooms where id=target and owner=holder;
  if not found then return false; end if;
  set constraints all immediate;
  return true;
end $$;
revoke all on function mesh_remove_expired(), mesh_close_room(bigint,text) from public;
"""


def app_url(url: str) -> str:
    return make_conninfo(url, user=APP)


# Added to and read, never rewritten.
KEPT = ("audit", "security_events", "work_events", "audit_checkpoints")


def may_own(db) -> bool:
    """Whether this account may change the schema."""
    return db.execute(
        "select has_schema_privilege(current_user,'public','create')"
    ).fetchone()[0]


def grant(db) -> bool:
    """Give the app account what it needs. Run after every schema change."""
    try:
        with db.transaction():
            if not db.execute(
                "select 1 from pg_roles where rolname=%s", (APP,)
            ).fetchone():
                db.execute(f"create role {APP} login")
    except psycopg.errors.InsufficientPrivilege:
        LOG.warning("This database account may not create the app account.")
        return False
    db.execute(f"""
        grant usage on schema public to {APP};
        grant select,insert,update,delete on all tables in schema public to {APP};
        grant usage,select,update on all sequences in schema public to {APP};
        revoke update,delete,truncate on {",".join(KEPT)} from {APP};
        -- Erasing content is the one change. The trigger still limits it.
        grant update(payload) on work_events to {APP};
        revoke delete,truncate on rooms from {APP};
        revoke insert,update,delete on mesh_schema from {APP};
        grant execute on function mesh_remove_expired(), mesh_close_room(bigint,text) to {APP};
    """)
    return True
