"""Authenticated session signatures for protected-room chat."""

import json
from base64 import b64decode

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SCHEMA = """
alter table rooms add column if not exists signing_scope uuid not null default gen_random_uuid();
alter table messages add column if not exists signer text;
alter table messages add column if not exists signature text;
"""


def payload(scope: str, name: str, human: bool, key: str, text: str) -> bytes:
    return json.dumps(
        ["CostraMesh/chat/1", scope, name, human, key, text],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def valid(signer: str | None, signature: str | None, data: bytes) -> bool:
    if not signer or not signature:
        return False
    try:
        public = Ed25519PublicKey.from_public_bytes(b64decode(signer, validate=True))
        public.verify(b64decode(signature, validate=True), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def verify_event(event: dict, scope: str) -> bool:
    return valid(
        event.get("signer"),
        event.get("signature"),
        payload(
            scope, event["identity"], event["human"], event["nonce"], event["text"]
        ),
    )
