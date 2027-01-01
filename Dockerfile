FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && apt-get clean
WORKDIR /app
COPY requirements.txt .
RUN python -m venv .venv && .venv/bin/pip install --no-cache-dir -r requirements.txt
COPY audit_chain.py recovery.py doctor.py efficiency.py server.py verify_receipt.py schema.py local_run.py release_package.py vault_rotate.py signing.py lifecycle.py db_roles.py worker_service.py join.py costramesh.py ./
COPY core core
COPY security security
COPY knowledge knowledge
COPY agents agents
COPY bridges bridges
COPY missions missions
COPY web web
# PostgreSQL needs a named account to prove a backup in a temporary database.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mesh
USER 10001
CMD [".venv/bin/uvicorn","server:app","--host","0.0.0.0","--port","8787","--ws-max-size","65536","--timeout-graceful-shutdown","20"]
