"""Recognise what looks like a credential, before text is stored for good.

This catches common forms and is no proof that a text is clean. Values that the server
knows, such as provider keys, are removed where they are used.
"""

import re

# They run on long texts while the whole server waits, so no pattern may try the same
# characters again from every start: a name starts only at its first character, and the
# first part of a token has a limit.
PATTERNS = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"\b(?:sk|rk|pk)[-_](?:ant-|proj-|live_|test_)?[A-Za-z0-9_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|\bglpat-[A-Za-z0-9_-]{20,}",
    r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[A-Za-z0-9_-]{35}",
    r"\beyJ[A-Za-z0-9_-]{10,500}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    # Keys of CostraMesh itself.
    r"\b(?:cm|cmw|cmi|cms)_[A-Za-z0-9_-]{24,}",
    r"(?i)\b(?:authorization|proxy-authorization)\s*:\s*(?:bearer|basic)\s+[^\s\"']{8,}",
    r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*",
    r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)",
    # name=value and "name": "value", when the value is long enough to be real.
    (
        r"(?i)(?<![A-Za-z0-9_-])[A-Za-z0-9_-]*(?:password|passwd|secret|api[-_]?key|access[-_]?key|"
        r"auth[-_]?token|private[-_]?key)[\"']?\s*[:=]\s*[\"']?[^\s\"',;{}\[\]<>()]{8,}"
    ),
)
SECRET = re.compile(
    "|".join(f"(?:{p})" for p in PATTERNS).replace("(?i)", ""), re.IGNORECASE
)
MARK = "[redacted]"


def redact(value):
    """The same value with everything that looks like a credential replaced."""
    if isinstance(value, str):
        return SECRET.sub(MARK, value)
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact(item) for item in value]
    return value


def suspicious(text):
    return bool(SECRET.search(text))
