"""Text-only model adapters and normalized usage receipts."""

from dataclasses import dataclass

import httpx

from core import limits

# What a provider says when its answer stops before the model has finished.
CUT = frozenset(
    (
        "length",
        "max_tokens",
        "model_context_window_exceeded",
        "pause_turn",
        "content_filter",
        "refusal",
    )
)


timeout = limits.model_timeout


def lease_seconds() -> int:
    """How long a worker holds a step for one request: more than the request can take,
    with the connection and the wait each allowed the full timeout."""
    return max(150, int(2 * timeout()) + 30)


def cut_reason(stop) -> str:
    """Why an answer is incomplete, in words for a person."""
    if stop in ("length", "max_tokens"):
        return "The model reached its output limit."
    return f"The model service ended the answer early ({stop})."


class Rejected(Exception):
    """The provider rejected the request before returning a generation.

    Its text is the HTTP status, never the provider's message."""


class UnknownOutcome(Exception):
    """The request may have been accepted; automatic retry is unsafe."""


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int | None  # None: the provider did not say.
    output_tokens: int | None
    cached_tokens: int | None = 0
    stop: str = ""  # The provider's own reason for the end of the answer.

    @property
    def incomplete(self) -> bool:
        return self.stop in CUT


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
            # The system part repeats from request to request, so it may be cached.
            # A provider ignores the mark for a text below its smallest cached size.
            "system": [
                {
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": messages,
        }
    elif provider == "ollama":
        url = "http://127.0.0.1:11434/api/chat"
        payload = {
            "model": model,
            "stream": False,
            # Without num_ctx Ollama uses a small window and drops the start of a prompt.
            "options": {
                "num_predict": limit,
                "num_ctx": limits.ollama_context(),
            },
            "messages": [{"role": "system", "content": system}, *messages],
        }
    else:
        raise Rejected
    try:
        # Fixed destinations only. Ignore proxy environment and never follow redirects.
        with httpx.Client(
            timeout=timeout(), trust_env=False, follow_redirects=False
        ) as client:
            response = client.post(url, headers=headers, json=payload)
    except httpx.RequestError as exc:
        raise UnknownOutcome from exc
    if response.status_code in (400, 401, 403, 404, 422, 429):
        raise Rejected(str(response.status_code))
    if response.is_error or response.is_redirect:
        raise UnknownOutcome
    try:
        data = response.json()
        if provider == "openai":
            usage = data.get("usage") or {}
            choice = data["choices"][0]
            stop = choice.get("finish_reason") or ""
            content = choice["message"]["content"]
            completion = Completion(
                content if content is not None or stop not in CUT else "",
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
                (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0),
                stop,
            )
        elif provider == "anthropic":
            usage = data.get("usage") or {}
            cached = usage.get("cache_read_input_tokens", 0)
            completion = Completion(
                "\n".join(
                    item["text"] for item in data["content"] if item["type"] == "text"
                ),
                usage["input_tokens"]
                + usage.get("cache_creation_input_tokens", 0)
                + cached
                if "input_tokens" in usage
                else None,
                usage.get("output_tokens"),
                cached,
                data.get("stop_reason") or "",
            )
        else:
            completion = Completion(
                data["message"]["content"],
                # Ollama leaves this out when the whole prompt was in its cache.
                data.get("prompt_eval_count"),
                data.get("eval_count"),
                stop=data.get("done_reason") or "",
            )
        if not isinstance(completion.text, str) or not all(
            tokens is None or (type(tokens) is int and tokens >= 0)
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
