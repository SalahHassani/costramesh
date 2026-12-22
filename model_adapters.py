"""Text-only model adapters and normalized usage receipts."""

from dataclasses import dataclass

import httpx


class Rejected(Exception):
    """The provider rejected the request before returning a generation."""


class UnknownOutcome(Exception):
    """The request may have been accepted; automatic retry is unsafe."""


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0


def complete(provider, model, key, system, messages, limit):
    if provider == "deterministic":
        return Completion(
            "Received: " + messages[-1]["content"][: min(1200, limit * 3)], 0, 0
        )
    headers = {}
    if provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers["Authorization"] = "Bearer " + key
        payload = {
            "model": model,
            "max_completion_tokens": limit,
            "store": False,
            "messages": [{"role": "system", "content": system}, *messages],
        }
    elif provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        payload = {
            "model": model,
            "max_tokens": limit,
            "system": system,
            "messages": messages,
        }
    elif provider == "ollama":
        url = "http://127.0.0.1:11434/api/chat"
        payload = {
            "model": model,
            "stream": False,
            "options": {"num_predict": limit},
            "messages": [{"role": "system", "content": system}, *messages],
        }
    else:
        raise Rejected
    try:
        # Fixed destinations only. Ignore proxy environment and never follow redirects.
        with httpx.Client(
            timeout=30, trust_env=False, follow_redirects=False
        ) as client:
            response = client.post(url, headers=headers, json=payload)
    except httpx.RequestError as exc:
        raise UnknownOutcome from exc
    if response.status_code in (400, 401, 403, 404, 422, 429):
        raise Rejected
    if response.is_error or response.is_redirect:
        raise UnknownOutcome
    try:
        data = response.json()
        if provider == "openai":
            usage = data["usage"]
            completion = Completion(
                data["choices"][0]["message"]["content"],
                usage["prompt_tokens"],
                usage["completion_tokens"],
                usage.get("prompt_tokens_details", {}).get("cached_tokens", 0),
            )
        elif provider == "anthropic":
            usage = data["usage"]
            cached = usage.get("cache_read_input_tokens", 0)
            completion = Completion(
                "\n".join(
                    item["text"] for item in data["content"] if item["type"] == "text"
                ),
                usage["input_tokens"]
                + usage.get("cache_creation_input_tokens", 0)
                + cached,
                usage["output_tokens"],
                cached,
            )
        else:
            completion = Completion(
                data["message"]["content"],
                data["prompt_eval_count"],
                data["eval_count"],
            )
        if not isinstance(completion.text, str) or not all(
            type(tokens) is int and tokens >= 0
            for tokens in (
                completion.input_tokens,
                completion.output_tokens,
                completion.cached_tokens,
            )
        ):
            raise ValueError
        return completion
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise UnknownOutcome from exc
