"""The database account the app works with: it adds records and cannot rewrite them.

The owner of the database runs the schema and the grants. The app then connects as
`costramesh_app`, which owns nothing. It therefore cannot switch off the triggers that
keep the audit records, and cannot change, delete or truncate those records. A sandbox
and its records leave only through the two functions below.

`python -m db_roles` does the owner's part for a PostgreSQL server of your own.
"""

import os

import psycopg
from psycopg import sql

from core.app_role import APP


def main():
    import server
    from core import secret_files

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
