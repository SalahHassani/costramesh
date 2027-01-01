"""Run CostraMesh jobs independently of the HTTP application."""

import argparse
import asyncio
import logging
import os
import signal
from dataclasses import dataclass

import psycopg

import schema
from agents import worker_runtime
from core import limits, secret_files
from security import access_control

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Database:
    url: str

    def connect(self):
        return psycopg.connect(self.url, connect_timeout=3)


def schema_ready(database):
    with database.connect() as db:
        status = db.execute(
            "select to_regclass('mesh_restore_pending'),to_regclass('mesh_schema')"
        ).fetchone()
        if status[0] or not status[1]:
            return False
        return db.execute("select revision from mesh_schema").fetchone() == (
            schema.VERSION,
        )


async def serve(database, concurrency, startup_timeout):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signal_number, stop.set)
    try:
        deadline = loop.time() + startup_timeout
        while not stop.is_set():
            try:
                if await asyncio.to_thread(schema_ready, database):
                    LOG.info("CostraMesh worker ready with %s lanes.", concurrency)
                    await worker_runtime.run(
                        database,
                        access_control.PolicyEngine(),
                        stop,
                        concurrency=concurrency,
                        worker_kind="standalone",
                    )
                    return 0
            except psycopg.Error:
                pass
            if loop.time() >= deadline:
                LOG.error(
                    "PostgreSQL is unavailable or the API has not applied the matching schema."
                )
                return 1
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except TimeoutError:
                pass
        return 0
    finally:
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(signal_number)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--concurrency", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--startup-timeout", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.startup_timeout <= 300:
        parser.error("--startup-timeout must be from 1 to 300 seconds")
    secret_files.load()
    limits.check()
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("Set DATABASE_URL to the API's PostgreSQL database.")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return asyncio.run(serve(Database(url), args.concurrency, args.startup_timeout))


if __name__ == "__main__":
    raise SystemExit(main())
