"""The few calls that go from a lower module to a higher one.

The higher module provides the function when it is imported, so the lower one needs no
import of it. A call that nothing provides fails: a check can never be skipped silently.
"""

from collections.abc import Callable
from typing import Any

_provided: dict[str, Callable[..., Any]] = {}


def provides(name):
    def keep(function):
        _provided[name] = function
        return function

    return keep


def call(name, *args, **kwargs):
    return _provided[name](*args, **kwargs)


NEEDED = (
    "access_revoked",
    "check_acceptance",
    "decide_tool",
    "granted_tools",
    "mission_reopened",
    "run_ended",
    "team_changed",
)


def missing():
    return [name for name in NEEDED if name not in _provided]
