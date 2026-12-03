# syntax=docker/dockerfile:1

ARG PYTHON_VERSION=3.14
ARG UV_VERSION=0.13

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# ---- builder: resolve dependencies into /app/.venv ----
FROM python:${PYTHON_VERSION}-slim AS builder

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Dependencies first, in their own layer, so code changes don't reinstall them.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev

COPY pyproject.toml uv.lock ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---- test: the builder plus dev dependencies and the test suite ----
# docker compose run --rm tests              (arguments go to pytest, e.g. -k allocator)
FROM builder AS test
RUN --mount=type=cache,target=/root/.cache/uv     uv sync --locked --no-editable
COPY config ./config
COPY tests ./tests
ENTRYPOINT ["uv", "run", "--no-sync", "pytest"]

# ---- runtime: only the venv, no uv, no sources, non-root ----
FROM python:${PYTHON_VERSION}-slim AS runtime

RUN groupadd --system app && useradd --system --gid app --no-create-home app

WORKDIR /app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
# The station layouts: the default and the examples. EMS_CONFIG picks one;
# Compose mounts ./config over this, so edits apply without a rebuild.
COPY config /app/config

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    EMS_CONFIG=/app/config/station.yaml

USER app
EXPOSE 8000

# The slim image has no curl, so use the stdlib.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]

# Open SSE streams never end on their own: give them 5 s on shutdown, then close.
CMD ["uvicorn", "ems.main:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-graceful-shutdown", "5"]
