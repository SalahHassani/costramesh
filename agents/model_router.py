"""Capability-aware selection for the explicitly configured provider and models."""

from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import languages, limits
from core.languages import Tag as LanguageTag

Preference = Literal["balanced", "economy", "quality"]


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    languages: list[LanguageTag] = Field(default_factory=list, max_length=24)
    accepts_json: bool = True
    input_capacity_bytes: int = Field(default=64000, ge=512, le=2_000_000)
    quality_rank: int = Field(default=5, ge=0, le=10)
    input_cost_microunits: int | None = Field(default=None, ge=0, le=100_000_000)
    output_cost_microunits: int | None = Field(default=None, ge=0, le=100_000_000)


@dataclass(frozen=True)
class Candidate:
    identifier: str
    index: int
    quality: int
    availability: int
    latency: int
    estimated_cost: int | None


def recent(db, room, agent):
    """Use only the selected agent's room-local outcomes."""
    stats: dict[str, dict[str, int]] = {}
    rows = db.execute(
        """select state,route,receipt from (
            select state,route,receipt,created as stamp from generation_runs
            where room=%s and agent=%s and state in ('completed','empty','incomplete','failed','indeterminate')
            union all
            select s.state,s.route,s.receipt,s.started as stamp
            from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
            where r.room=%s and r.agent=%s and s.state in ('completed','empty','incomplete','failed','indeterminate')
        ) observations order by stamp desc limit 30""",
        (room, agent, room, agent),
    )
    for state, route, receipt in rows:
        receipt = receipt or {}
        for attempt in receipt.get("attempts", []):
            name = attempt["model"]
            key = route["provider"] + "/" + name
            model = stats.setdefault(
                key, {"success": 0, "failure": 0, "latency": 0, "measured": 0}
            )
            if attempt["state"] == "completed":
                model["success"] += 1
                if (
                    isinstance(receipt.get("latency_ms"), int)
                    and receipt["latency_ms"] >= 0
                ):
                    model["latency"] += receipt["latency_ms"]
                    model["measured"] += 1
            else:
                model["failure"] += 1
        if not receipt.get("attempts") and state == "indeterminate":
            key = route["provider"] + "/" + route["model"]
            stats.setdefault(
                key, {"success": 0, "failure": 0, "latency": 0, "measured": 0}
            )["failure"] += 1
    return stats


def limit(config, model):
    """Bytes of input that this model takes."""
    most = (
        config.get("model_specs", {}).get(model, {}).get("input_capacity_bytes", 64000)
    )
    if config["provider"] == "ollama":
        # A longer prompt loses its start without a word, and the answer needs room too.
        window = limits.ollama_context() - config["max_output_tokens"]
        most = min(most, max(0, window) * limits.BYTES_PER_TOKEN)
    return most


def capacity(config):
    """The most any configured model takes."""
    models = [config.get("model"), *config.get("alternative_models", [])]
    return max(limit(config, model) for model in models)


def find(config, output_language, input_bytes, required_json, stats):
    models = list(
        dict.fromkeys(
            filter(None, [config["model"], *config.get("alternative_models", [])])
        )
    )
    specs = config.get("model_specs", {})
    candidates = []
    for index, model in enumerate(models):
        spec = specs.get(model, {})
        if required_json and not spec.get("accepts_json", True):
            continue
        if input_bytes > limit(config, model):
            continue
        offered = spec.get("languages") or config.get("model_languages", {}).get(
            model, config["languages"]
        )
        if not languages.supports(offered, [output_language]):
            continue
        rates = spec.get("input_cost_microunits"), spec.get("output_cost_microunits")
        cost = None
        if rates[0] is not None and rates[1] is not None:
            cost = (
                input_bytes * rates[0] + config["max_output_tokens"] * rates[1] + 999999
            ) // 1_000_000
        health = stats.get(config["provider"] + "/" + model, {})
        availability = (
            (health.get("failure", 0) + 1)
            * 100
            // (health.get("success", 0) + health.get("failure", 0) + 2)
        )
        latency = health.get("latency", 0) // max(1, health.get("measured", 0))
        candidates.append(
            Candidate(
                model, index, spec.get("quality_rank", 5), availability, latency, cost
            )
        )
    return candidates


def choose(config, requested, input_bytes, *, required_json=False, stats=None):
    provider = config["provider"]
    if provider == "deterministic":
        return {
            "provider": provider,
            "model": "deterministic",
            "reason": "local deterministic mode",
            "fallbacks": [],
        }
    models = find(
        config, requested.output_language, input_bytes, required_json, stats or {}
    )
    if provider == "external" or not models:
        raise HTTPException(
            409,
            "No configured model meets the language, context and action requirements.",
        )
    short = input_bytes < 700
    economy = requested.preference == "economy" or (
        requested.preference == "balanced" and short
    )

    # Configuration order is the fallback ranking when no price metadata exists.
    def score(candidate):
        if economy:
            price = candidate.estimated_cost
            return (
                candidate.availability >= 75,
                price is None,
                price if price is not None else -candidate.index,
                -candidate.quality,
                candidate.latency,
                candidate.index,
            )
        return (
            candidate.availability >= 75,
            -candidate.quality,
            candidate.availability,
            candidate.index,
            candidate.latency,
        )

    ranked = sorted(models, key=score)
    if requested.model is not None:
        exact = next(
            (
                candidate
                for candidate in ranked
                if candidate.identifier == requested.model
            ),
            None,
        )
        if exact is None:
            raise HTTPException(
                422,
                "Choose a configured model that supports the requested language and action requirements.",
            )
        selected, reason = exact, "explicit eligible model selection"
    else:
        selected = ranked[0]
        reason = (
            "eligible economy route"
            if economy
            else "eligible quality and availability route"
        )
    route = {
        "provider": provider,
        "model": selected.identifier,
        "reason": reason,
        "fallbacks": []
        if requested.model
        else [candidate.identifier for candidate in ranked if candidate != selected][
            :2
        ],
    }
    if selected.estimated_cost is not None:
        route["estimated_cost_microunits"] = selected.estimated_cost
    return route
