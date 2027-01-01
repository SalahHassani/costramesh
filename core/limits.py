"""One place for the limits on what a model is sent and how long it may take.

Every setting is checked when a program starts, so a typing mistake stops it there with a
message, and not in the middle of a task."""

import os

# How many bytes of English one token of a local model covers, on the careful side.
BYTES_PER_TOKEN = 3


def setting(name, default, least, most):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw) if isinstance(default, float) else int(raw)
    except ValueError:
        value = None
    # A comparison with "nan" or "inf" fails too, so neither can mean "no limit".
    if value is None or not least <= value <= most:
        raise ValueError(
            f"{name} must be a number from {least} to {most}, not {raw!r}."
        )
    return value


def model_timeout() -> float:
    """Seconds a provider may stay silent."""
    return setting("MESH_MODEL_TIMEOUT", 120.0, 1, 3600)


def ollama_context() -> int:
    """Tokens of the window that a local model is asked to use."""
    return setting("MESH_OLLAMA_CONTEXT", 8192, 2048, 1_000_000)


def chat_context() -> int:
    """Characters of earlier messages that a chat reply is given."""
    return setting("MESH_CHAT_CONTEXT", 12_000, 2000, 60_000)


def check():
    model_timeout(), ollama_context(), chat_context()


# What may be left out of a task that is too long, in this order. Instructions, criteria,
# inputs from other tasks, messages and shared memory are never in this list.
OPTIONAL = (
    ("recent_checkpoints", "earlier checkpoints", 1),
    ("shared_evidence", "pieces of shared evidence", 0),
    ("memory", "personal memories", 0),
)


def fit(payload, measure, most):
    """Shorten a task packet until it is at most `most`, and write into it what was left
    out, so the model does not take a part for the whole. Returns that list."""
    gone = dict.fromkeys((key for key, _, _ in OPTIONAL), 0)
    left: list[str] = []
    for key, words, keep in OPTIONAL:
        while measure() > most and len(payload.get(key) or []) > keep:
            # Checkpoints run from old to new. The other lists run from best to worst.
            payload[key].pop(0 if key == "recent_checkpoints" else -1)
            gone[key] += 1
            left = [f"{gone[k]} {w}" for k, w, _ in OPTIONAL if gone[k]]
            payload["left_out"] = left
    return left
