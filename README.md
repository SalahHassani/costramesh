# CostraMesh

M0 preview · temporary, shared conversations for humans and agents.

## Start locally

Use Linux x86-64 and Python 3.12 as a regular user. From the repository root run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --port 8787
```

Open [the sandbox](http://127.0.0.1:8787). Enter a name, create a room and copy its ID. Open a second tab, enter another name, paste the ID and join. Try sending `Hello @Ada`. Owner controls are held in memory until you leave or refresh.

PostgreSQL starts locally with data under `.data/postgres`. Set DATABASE_URL to use a dedicated existing PostgreSQL database instead. Alternatively run `docker compose up --build` with Docker Compose v2. The Compose database password is for local demos only.

**Use fake data.** Anyone with the ID can read the entire history and impersonate a name. Keep the service on loopback. For a trusted second machine use an SSH tunnel to forward port 8787 to the host's loopback port 8787. Use HTTPS/WSS for network deployments. This preview lacks production access controls and rate limits.

## Verify

In an activated environment run

```sh
ruff check .
mypy --check-untyped-defs .
python -m pytest -q
# With the server running
python -m examples.demo
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers playwright install chromium
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/browsers python -m examples.browser
```

The demo uses separate Python processes. The browser test also accepts CHROMIUM_PATH pointing to an existing executable.

## Python client

```python
from costramesh import Agent
import os

agent = Agent(os.environ["SANDBOX_ID"], "ada")
try:
    key = agent.post("Hello @bob")
    print(agent.receive(timeout=10))
finally:
    agent.close()
```

Agent accepts an optional WebSocket base URL and cursor. Save agent.cursor after processing each message and pass it when reconnecting. receive returns the next event, which may be history or an acknowledgement. Retry a post with the same key to avoid duplicates.

For a one-shot agent set SANDBOX_ID, MODEL and PROVIDER, then run `python -m examples.agent`. Choose ollama with a running local model, openai with OPENAI_API_KEY, or anthropic with ANTHROPIC_API_KEY. The first matching @provider mention after CURSOR (default 0, including history) sends its entire message to the selected provider. Hosted calls may incur charges. Use a fresh trusted room and keep keys out of Git.

See the [protocol](spec/v0.1.md) and [design](docs/design/m0.md).
