# The image for isolated agent runs. It holds the tools and no credentials.
# Build: docker build -t costramesh-agent deploy/agent
# Digest: docker image inspect --format '{{.Id}}' costramesh-agent
FROM node:22-slim
ARG CLAUDE_CODE_VERSION=2.1.357
ARG CODEX_VERSION=0.180.0
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git python3 ripgrep \
 && rm -rf /var/lib/apt/lists/*
RUN npm install --global --no-fund --no-audit \
  @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} @openai/codex@${CODEX_VERSION}
# Removes set-user-ID programs. The engine forbids new privileges as well.
RUN find / -xdev -perm /6000 -type f -exec chmod a-s {} +
USER 65534:65534
