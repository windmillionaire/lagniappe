FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv-runtime

FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017 AS builder
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /workspace
COPY --from=uv-runtime /uv /usr/local/bin/uv
COPY mcp/pyproject.toml mcp/uv.lock mcp/README.md mcp/
RUN uv sync --project mcp --locked --group test --no-install-project --no-editable
COPY mcp/src mcp/src
RUN uv sync --project mcp --locked --group test --no-editable --no-build-isolation --offline
# The build backend is in the test group; strip it and pytest after installation.
RUN uv sync --project mcp --locked --no-default-groups --no-editable --offline --no-build

FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /workspace/mcp/.venv /workspace/mcp/.venv
USER 65532:65532
ENTRYPOINT ["/workspace/mcp/.venv/bin/python", "-m", "lagniappe_mcp.server"]
