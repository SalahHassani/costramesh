# The isolation tests' image: node for the entry script, Python for the scripted tool.
FROM node:22-slim AS node
FROM python:3.12-slim
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY scripted_cli.py /usr/local/bin/claude
COPY scripted_cli.py /usr/local/bin/codex
