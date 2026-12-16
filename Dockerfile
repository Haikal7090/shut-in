FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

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

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin shutin

WORKDIR /app
COPY LICENSE /app/LICENSE
COPY data/README.md /app/data/README.md
COPY config /app/config
COPY data/processed /app/data/processed

ENV SHUTIN_CONFIG_DIR=/app/config \
    SHUTIN_DATA_DIR=/app/data/processed \
    SHUTIN_CORS_ORIGINS=* \
    PORT=8000

USER shutin
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"]

CMD ["sh", "-c", "exec uvicorn shutin_api.main:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\""]