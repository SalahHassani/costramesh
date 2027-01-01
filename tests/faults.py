"""Failures that a test switches on, one at a time.

They are patched in by the test and never by a setting, so a running server has no switch
that breaks it.
"""

import psycopg

from agents import model_adapters, tool_runtime

# What each fault raises. The names are the ones used in docs/failures.md.
FAULTS = {
    "model timeout": model_adapters.UnknownOutcome("timed out"),
    "provider unavailable": model_adapters.Rejected("HTTP 503"),
    "database gone": psycopg.OperationalError("the connection was lost"),
    "tool connection lost": TimeoutError(),
}


def fail(monkeypatch, target, name, fault, times=1):
    """Make the next `times` calls of target.name fail. Answers the count of failures."""
    real = getattr(target, name)
    hits: list[str] = []

    def broken(*args, **values):
        if len(hits) < times:
            hits.append(fault)
            raise FAULTS[fault]
        return real(*args, **values)

    monkeypatch.setattr(target, name, broken)
    return hits


def model(monkeypatch, fault, times=1):
    return fail(monkeypatch, model_adapters, "complete", fault, times)


def tool(monkeypatch, tool_id, side_effect=True):
    """A connected tool whose connection drops in the middle of its call."""

    def broken(*args):
        raise FAULTS["tool connection lost"]

    monkeypatch.setitem(
        tool_runtime.BUILTINS,
        tool_id,
        tool_runtime.Builtin(
            "Remote",
            tool_runtime.schema(()),
            broken,
            side_effect=side_effect,
            external=True,
        ),
    )
