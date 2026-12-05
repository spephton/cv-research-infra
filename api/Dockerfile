# syntax=docker/dockerfile:1
# Build from the repository root:  docker build -f api/Dockerfile -t cvr-api .

FROM node:22-slim AS viewer
RUN corepack enable
WORKDIR /viewer
COPY viewer/package.json viewer/pnpm-lock.yaml viewer/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY viewer/ ./
RUN pnpm build

FROM python:3.13-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.29 /uv /bin/uv
WORKDIR /src
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock .python-version ./
COPY api/pyproject.toml api/pyproject.toml
COPY cli/pyproject.toml cli/pyproject.toml
COPY collector/pyproject.toml collector/pyproject.toml
# Dependencies first, so code changes don't reinstall them.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package cvr-api --extra sky
COPY api/ api/
COPY collector/ collector/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package cvr-api --extra sky \
    && uv build --package cvr-collector --wheel --out-dir /wheels

FROM python:3.13-slim-bookworm
# SkyPilot's client shells out to ssh and rsync for logs.
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client rsync \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 cvr
COPY --from=build /src/.venv /src/.venv
COPY --from=build /wheels /opt/cvr/wheels
COPY --from=viewer /viewer/dist /opt/cvr/viewer
ENV PATH=/src/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    CVR_HOST=0.0.0.0 \
    CVR_PORT=8000 \
    CVR_VIEWER_DIR=/opt/cvr/viewer \
    CVR_COLLECTOR_WHEEL=/opt/cvr/wheels/cvr_collector-0.1.0-py3-none-any.whl
USER cvr
WORKDIR /home/cvr
EXPOSE 8000
CMD ["cvr-api"]
