# Evidence register

What is claimed, and what shows it. A capability with no row here has not been checked for this release. Kinds of evidence: **test** (automated, scripted agents and fixtures, no model), **browser** (a scripted browser run), **local model**, **real provider**, **people**. Runs that need credits, people or devices are in [real runs](real-runs.md), and none of them is counted here until it has a record.

| Claim (v0.2.0) | Evidence | Kind | Not shown |
|---|---|---|---|
| M109: one inbox for decisions, with history; a repeated external request waits once; of two decisions at once one counts; a member who is not a coordinator cannot decide an external request | `tests/test_review_inbox.py`, `tests/test_control_room.py` | test | Use by a person; a real passkey device |
