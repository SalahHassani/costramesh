"""Where a piece of work stands, in one vocabulary.

A mission task has its own status and the state of its latest run. A task of the chat board
has other words for the same things. Every page reads the stage from here, so two of them
cannot tell a person two different things."""

LABELS = {
    "waiting": "Waiting",
    "waits": "Waits for inputs",
    "running": "Running",
    "review": "Needs you",
    "blocked": "Blocked",
    "failed": "Failed",
    "unaccepted": "Done, not accepted",
    "accepted": "Accepted",
    "cancelled": "Cancelled",
}
# A run in one of these states waits for a person, whatever its task says.
ASKS = ("waiting_for_human", "verifying", "indeterminate")
BOARD = {
    "open": "waiting",
    "offered": "waiting",
    "active": "running",
    "blocked": "blocked",
    "review": "review",
    "done": "accepted",
    "cancelled": "cancelled",
}


def of_mission(status, run_state, accepted, ready):
    if status == "cancelled":
        return "cancelled"
    if status == "completed":
        return "accepted" if accepted else "unaccepted"
    if run_state in ASKS:
        return "review"
    if status in ("blocked", "failed"):
        return status
    if status == "running":
        return "running"
    return "waiting" if ready else "waits"
