"""Numbers for the operator's monitoring, in the text format of Prometheus.

They are counts of the whole installation, without a name or content of any sandbox.
/metrics answers only to MESH_METRICS_TOKEN, and to nobody without it.
"""

import hmac
import os

import psycopg
from fastapi import APIRouter, Header, HTTPException, Response

from core import api_state

# name, help, query. A query with two columns gives one line for each first column.
NUMBERS = (
    (
        "processes",
        "API processes that are alive",
        (
            "select count(*) from api_processes "
            f"where seen>clock_timestamp()-interval '{api_state.ALIVE} seconds'"
        ),
    ),
    ("sessions", "Connected participants", f"select count(*) from {api_state.FROM}"),
    ("sandboxes", "Sandboxes", "select count(*) from rooms where expires>now()"),
    (
        "runs",
        "Agent runs by state",
        "select state,count(*) from agent_runs group by state",
    ),
    (
        "oldest_ready_run_seconds",
        "Age of the oldest run that waits for a worker",
        (
            "select coalesce(max(extract(epoch from clock_timestamp()-created)),0) from agent_runs "
            "where state='ready'"
        ),
    ),
    (
        "workers",
        "Background workers that are alive",
        (
            "select count(*) from worker_heartbeats "
            "where seen>clock_timestamp()-interval '20 seconds'"
        ),
    ),
    (
        "agent_workers",
        "Connected workers of external agents",
        "select count(*) from gateway_workers where heartbeat>clock_timestamp()-interval '45 seconds'",
    ),
    (
        "events_per_minute",
        "Mission events in the last five minutes, for each minute",
        "select count(*)/5.0 from work_events where created>clock_timestamp()-interval '5 minutes'",
    ),
    (
        "refusals",
        "Refused attempts in the last five minutes",
        (
            "select count(*) from security_events "
            "where refused and at>clock_timestamp()-interval '5 minutes'"
        ),
    ),
    (
        "audit_breaks",
        "Changes of audit records outside the application in the last day",
        (
            "select count(*) from security_events "
            "where kind='audit.broken' and at>clock_timestamp()-interval '1 day'"
        ),
    ),
    (
        "database_connections",
        "Open connections to PostgreSQL",
        "select count(*) from pg_stat_activity where backend_type='client backend'",
    ),
    (
        "database_connections_most",
        "Connections that PostgreSQL allows",
        "select current_setting('max_connections')::int",
    ),
    (
        "database_bytes",
        "Size of the database",
        "select pg_database_size(current_database())",
    ),
)


def lines(db):
    for name, text, query in NUMBERS:
        yield f"# HELP costramesh_{name} {text}"
        yield f"# TYPE costramesh_{name} gauge"
        for row in db.execute(query):
            label = f'{{state="{row[0]}"}}' if len(row) == 2 else ""
            yield f"costramesh_{name}{label} {float(row[-1]):g}"


def routes(store):
    router = APIRouter()

    @router.get("/metrics")
    def read(authorization: str = Header(default="")):
        token = os.getenv("MESH_METRICS_TOKEN", "")
        if not token or not hmac.compare_digest(
            authorization.encode(), f"Bearer {token}".encode()
        ):
            raise HTTPException(401)
        try:
            with store.read_transaction() as db:
                return Response("\n".join(lines(db)) + "\n", media_type="text/plain")
        except psycopg.Error as error:
            raise HTTPException(503, "Storage unavailable") from error

    return router
