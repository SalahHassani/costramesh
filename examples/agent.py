"""One reply per invocation. Only run with a trusted sandbox."""

import os

import httpx

from costramesh import Agent


def answer(provider: str, prompt: str, model: str | None = None) -> str:
    model = model or os.environ["MODEL"]
    if provider == "anthropic":
        res = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"],
                "anthropic-version": "2023-06-01",
            },
            json={
                "model": model,
                "max_tokens": 300,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=90,
        )
        return res.raise_for_status().json()["content"][0]["text"]
    if provider == "ollama":
        return (
            httpx.post(
                "http://127.0.0.1:11434/api/generate",
                json={"model": model, "prompt": prompt, "stream": False},
                timeout=180,
            )
            .raise_for_status()
            .json()["response"]
        )
    if provider != "openai":
        raise ValueError(provider)
    return (
        httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=90,
        )
        .raise_for_status()
        .json()["choices"][0]["message"]["content"]
    )


if __name__ == "__main__":
    name = os.environ["PROVIDER"]
    agent = Agent(os.environ["SANDBOX_ID"], name, cursor=int(os.getenv("CURSOR", "0")))
    try:
        while True:
            message = agent.receive(None)
            if name in message.get("mentions", []) and message["identity"] != name:
                key = agent.post(answer(name, message["text"])[:4000])
                while agent.receive().get("key") != key:
                    pass
                print("Resume from", agent.cursor)
                break
    finally:
        agent.close()
