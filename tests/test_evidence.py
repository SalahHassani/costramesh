"""The evidence register must point at things that exist and say what it does not show."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
REGISTER = ROOT / "docs" / "evidence.md"


def claims():
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in REGISTER.read_text().splitlines()
        if line.startswith("| ") and line.count("|") == 5
        if not line.startswith("| Claim ")
    ]


def test_every_claim_names_its_proof_and_what_it_does_not_show():
    found = claims()
    assert len(found) > 10
    for claim, proof, kind, missing in found:
        assert proof and kind and missing, claim


def test_every_file_that_is_named_as_proof_exists():
    for claim, proof, _kind, _missing in claims():
        for name in re.findall(r"`((?:tests|docs|examples)/[\w./-]+)`", proof):
            assert (ROOT / name).is_file(), f"{claim}: {name}"


def test_the_links_of_the_register_and_the_report_lead_somewhere():
    for page in (REGISTER, ROOT / "docs" / "validation-report.md"):
        for target in re.findall(r"\]\(([^)#]+\.md)", page.read_text()):
            assert (page.parent / target).is_file(), f"{page.name}: {target}"
