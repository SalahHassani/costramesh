"""The database account the app works with: it adds records and cannot rewrite them.

The owner of the database runs the schema and the grants. The app then connects as
`costramesh_app`, which owns nothing. It therefore cannot switch off the triggers that
keep the audit records, and cannot change, delete or truncate those records. A sandbox
and its records leave only through the two functions below.

`python -m db_roles` does the owner's part for a PostgreSQL server of your own.
"""

import logging
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

LOG = logging.getLogger("costramesh.roles")
APP = "costramesh_app"
# Added to and read, never rewritten.
KEPT = ("audit", "security_events", "work_events", "audit_checkpoints")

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


def app_url(url: str) -> str:
    return make_conninfo(url, user=APP)


def main():
    import secret_files
    import server

    secret_files.load()
    url = os.getenv("DATABASE_URL")
    password = os.getenv("MESH_APP_DATABASE_PASSWORD")
    if not url or not password:
        raise SystemExit(
            "Set DATABASE_URL to the owner account and MESH_APP_DATABASE_PASSWORD."
        )
    server.store.setup(url)
    with psycopg.connect(url) as db:
        db.execute(
            sql.SQL("alter role {} password {}").format(
                sql.Identifier(APP), sql.Literal(password)
            )
        )
    print(f"The schema is current. Start the app with the account {APP}.")


if __name__ == "__main__":
    main()
