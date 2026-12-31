from uuid import UUID

import pytest
from fastapi import HTTPException

from agents import generation
from core import languages
from missions import planning


def test_language_tags_and_model_selection():
    profile = {
        "provider": "openai",
        "model": "general",
        "alternative_models": ["economy"],
        "languages": ["en", "de"],
        "model_languages": {"economy": ["en"]},
    }
    request = generation.Request(
        key="reply",
        agent=UUID("9ff26b9e-789a-4499-8091-b15fbb86b7ba"),
        preference="economy",
        output_language="de-DE",
    )
    route = generation.choose(profile, request, 10)
    assert route["model"] == "general" and route["fallbacks"] == []
    request.model = "economy"
    with pytest.raises(HTTPException, match="supports the requested language"):
        generation.choose(profile, request, 10)


def test_mixed_language_and_toolchain_requirements():
    mission = planning.Mission(
        revision=0,
        objective="Build a workspace",
        source_language="de",
        working_language="en",
        output_language="de-AT",
    )
    assert languages.supports(
        ["de", "en"],
        [
            mission.source_language,
            mission.working_language,
            mission.output_language,
        ],
    )
    assert not languages.supports(["de-DE", "en"], ["de-AT"])
    assert languages.technologies(["Python", "TypeScript"], ["python", "typescript"])
    assert not languages.technologies(["Python"], ["TypeScript"])
