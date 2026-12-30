"""An optional notice to the operator's phone: something waits for a person's decision.

The operator names one address (MESH_NOTIFY_URL), such as a private ntfy topic. The notice
carries no name, title, sandbox ID or token, so reading it gives no access to anything: the
decision is made in CostraMesh, after signing in as usual.
"""

import asyncio
import logging
import os
from urllib.parse import urlsplit

import httpx
import psycopg

# Every kind of decision that a person is asked to make, one row for each.
WAITING = """
select 'task:'||room||':'||id||':'||coalesce(body->>'revision','') from tasks where body->>'status'='review'
union all select 'file:'||id from file_requests where state='pending' and expires>now()
union all select 'outbound:'||id from outbound_requests where state='pending' and expires>now()
union all select 'member:'||id from membership_requests where state='requested' and expires>now()
"""
TEXT = "Something is waiting for your decision."
EVERY = 15  # seconds


def address(name, secure_only=True):
    url = os.getenv(name, "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and (local or not secure_only)
    ):
        raise ValueError(f"{name} must be an https address.")
    return url


def configuration():
    """(where to send, where CostraMesh is opened), or None when notices are off."""
    url = address("MESH_NOTIFY_URL")
    if not url:
        return None
    link = address("MESH_PUBLIC_URL", secure_only=False)
    # The link leaves this server, so it may not carry anything that signs a person in.
    if link and (
        urlsplit(link).query or urlsplit(link).fragment or "@" in urlsplit(link).netloc
    ):
        raise ValueError("MESH_PUBLIC_URL must be a plain address.")
    return url, link


def check(store, send, seen):
    """Send one notice when something new waits. `seen` keeps what has been told."""
    with store.connect() as db:
        waiting = {row[0] for row in db.execute(WAITING).fetchall()}
    if waiting - seen:
        send(TEXT)
    # Only after delivery, so a notice that failed is tried again.
    seen.clear()
    seen.update(waiting)


def post(url, link, text):
    headers = {"Title": "CostraMesh", **({"Click": link} if link else {})}
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
        client.post(url, content=text.encode(), headers=headers).raise_for_status()


async def run(store):
    settings = configuration()
    if not settings:
        return
    url, link = settings
    seen: set[str] = set()
    while True:
        try:
            await asyncio.to_thread(
                check, store, lambda text: post(url, link, text), seen
            )
        except (httpx.HTTPError, psycopg.Error) as error:
            # The address holds the secret topic, so only the kind of failure is logged.
            logging.getLogger(__name__).warning(
                "Notice deferred: %s", type(error).__name__
            )
        await asyncio.sleep(EVERY)
