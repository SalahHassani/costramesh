"""Opt-in live adapter smoke check. Normal CI uses local fixtures only."""

import os

import pytest

from agents import model_adapters


def test_explicit_live_provider_contract():
    provider = os.getenv("MESH_LIVE_PROVIDER")
    model = os.getenv("MESH_LIVE_MODEL")
    if provider not in ("openai", "anthropic", "ollama") or not model:
        pytest.skip(
            "Set MESH_LIVE_PROVIDER and MESH_LIVE_MODEL for a live provider check."
        )
    credentials = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
    if provider in credentials:
        if os.getenv("MESH_LIVE_ALLOW_PAID") != "1":
            pytest.skip("Hosted smoke checks require explicit spending authorization.")
        key = os.getenv(credentials[provider])
        if not key:
            pytest.skip("The selected hosted provider has no configured key.")
    else:
        key = ""
    result = model_adapters.complete(
        provider,
        model,
        key,
        "Be concise.",
        [{"role": "user", "content": "Reply with the single word ready."}],
        64,
    )
    assert "ready" in result.text.casefold()
    assert result.input_tokens > 0 and result.output_tokens > 0
