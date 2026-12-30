"""M103: every planned real run says what became of it, and a claim needs its record."""

import json
import re
from pathlib import Path

DOCS = Path(__file__).parents[1] / "docs"
ROW = re.compile(
    r"^\| (R\d+) \| \[[^]]+\]\(#[^)]+\) \| ([^|]+) \|(.*)\|$", re.MULTILINE
)


def test_every_planned_run_has_a_status_and_evidence_for_a_pass():
    text = (DOCS / "real-runs.md").read_text()
    rows = ROW.findall(text)
    planned = re.findall(r"^## (R\d+) · ", text, re.MULTILINE)
    assert planned and [key for key, _, _ in rows] == planned
    for key, status, record in rows:
        status = status.strip()
        assert status in ("passed", "failed", "not run"), key
        if status == "not run":
            continue
        links = re.findall(r"\]\((runs/[^)]+)\)", record)
        assert links, f"{key} claims {status} without a record"
        for link in links:
            found = (DOCS / link).read_text()
            if link.endswith(".json"):
                assert not json.loads(found).get("scripted"), f"{link} is a fixture"
