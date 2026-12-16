# syntax=docker/dockerfile:1
#
# SHUT-IN API container: FastAPI + The Medium + the in-process MCP server, with the committed
# config and processed demo slices baked in. No login, no secrets, no raw data.
#
# Build from the REPOSITORY ROOT (the context needs core/, mcp_server/, agent/, api/, config/ and
# data/processed/; the root .dockerignore sends only those):
#
#     docker build -f api/Dockerfile -t shutin-api .
#     docker run --rm -p 8000:8000 shutin-api
#     curl http://localhost:8000/health
#
# The server listens on $PORT (default 8000; most container hosts set it). Set
# SHUTIN_CORS_ORIGINS to the static frontend's origin. See docs/deploy.md.

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    SHUTIN_CORS_ORIGINS=* \\
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# The four SHUT-IN packages are not on PyPI. Install them (non-editable) in ONE pip command, so
# pip resolves their dependencies on each other (shutin-api -> shutin-agent -> shutin-mcp ->
# shutin-core[ingest]) from these local paths. Only pyproject.toml and the package sources are
# copied (no tests); they are deleted after the install.
COPY core/pyproject.toml /tmp/src/core/
COPY core/shutin_core /tmp/src/core/shutin_core
COPY mcp_server/pyproject.toml /tmp/src/mcp_server/
COPY mcp_server/shutin_mcp /tmp/src/mcp_server/shutin_mcp
COPY agent/pyproject.toml /tmp/src/agent/
COPY agent/shutin_agent /tmp/src/agent/shutin_agent
COPY api/pyproject.toml /tmp/src/api/
COPY api/shutin_api /tmp/src/api/shutin_api
RUN pip install "/tmp/src/core[ingest]" /tmp/src/mcp_server /tmp/src/agent /tmp/src/api \
    && rm -rf /tmp/src

# Unprivileged runtime user. The app only reads /app; nothing in it needs to be writable.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin shutin

WORKDIR /app
COPY LICENSE /app/LICENSE
COPY data/README.md /app/data/README.md
COPY config /app/config
COPY data/processed /app/data/processed

# Absolute paths: with a non-editable install the packages live in site-packages, so the
# repo-relative defaults in shutin_api/settings.py would not find config/ and data/.
# SHUTIN_CORS_ORIGINS is left unset here (default: the local Vite dev origins); set it at run time.
ENV SHUTIN_CONFIG_DIR=/app/config \
    SHUTIN_DATA_DIR=/app/data/processed \
    PORT=8000

USER shutin
EXPOSE 8000

# uvicorn listens only after the stages are loaded (about 7 s on a laptop, slower on free tiers).
# /health then answers 200, or 503 when the stress config put the app in degraded mode.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"]

# One worker: each worker loads every stage into memory, and free tiers have little RAM.
# `sh -c` expands $PORT; `exec` makes uvicorn PID 1 so it receives SIGTERM and shuts down cleanly.
CMD ["sh", "-c", "exec uvicorn shutin_api.main:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\""]
