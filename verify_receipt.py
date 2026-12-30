"""Check a CostraMesh mission receipt, without CostraMesh or an account.

    python verify_receipt.py receipt.json --public-key KEY

It needs Python 3.10 or newer and `pip install cryptography`. Get KEY from the owner of
the sandbox by another way than the receipt: a file cannot vouch for its own key.
A file cannot show whether the owner revoked its link later. Open the link for that.
"""

import argparse
import json
import sys
from base64 import b64decode
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

FORMAT = "costramesh.receipt/1"


def read(document, public):
    """The signed content, or an error that says why it cannot be trusted."""
    if set(document) != {"format", "body", "key", "signature"}:
        raise ValueError("The file has fields that a receipt does not have.")
    if document["format"] != FORMAT:
        raise ValueError("This is no receipt that this version can read.")
    if document["key"] != public:
        raise ValueError("The receipt names another key than yours.")
    try:
        Ed25519PublicKey.from_public_bytes(b64decode(public, validate=True)).verify(
            b64decode(document["signature"], validate=True),
            f"{FORMAT}\n{document['body']}".encode(),
        )
    except (InvalidSignature, ValueError):
        raise ValueError("The signature does not fit this content and key.") from None
    return json.loads(document["body"])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--public-key", required=True)
    chosen = parser.parse_args()
    try:
        found = read(json.loads(chosen.receipt.read_text()), chosen.public_key)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    print("Signature is valid. The content is as it was signed.")
    # A page can show anything. What counts is what was signed.
    text = json.dumps(found, indent=1, ensure_ascii=False)
    # A screen may lack some letters, which is no reason to fail.
    letters = sys.stdout.encoding or "ascii"
    print(text.encode(letters, "backslashreplace").decode(letters))
    accepted = found["accepted"]
    print(f"Accepted by {accepted['by']} at {accepted['at']}.")
    print(f"Issued {found['issued']}, valid until {found['expires']}.")
    if datetime.fromisoformat(found["expires"]) <= datetime.now(timezone.utc):  # noqa: UP017
        sys.exit("This receipt has expired.")


if __name__ == "__main__":
    main()
