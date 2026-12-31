# syntax=docker/dockerfile:1.7

# ------------------------------------------------------------------------------
# Stage 1: Build Frontend SPA
# ------------------------------------------------------------------------------
FROM node:22-slim AS frontend-builder
WORKDIR /build/frontend
RUN corepack enable && corepack prepare pnpm@10 --activate

COPY contracts/openapi.json /build/contracts/openapi.json
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src/ ./src/
RUN pnpm run build

# ------------------------------------------------------------------------------
# Stage 2: Build Python Backend & Bake Offline tiktoken Cache
# ------------------------------------------------------------------------------
FROM python:3.15-slim AS runtime
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends zstd \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    TIKTOKEN_CACHE_DIR=/app/.tiktoken_cache \
    STATIC_DIR=/app/static \
    DATA_DIR=/data

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /usr/local/bin/uv

COPY backend/pyproject.toml backend/uv.lock ./backend/
RUN uv sync --project backend --frozen --no-dev --no-install-project

# Cache the offline tokenizer with its pinned dependency, independently of source edits.
RUN mkdir -p "${TIKTOKEN_CACHE_DIR}" \
    && for attempt in 1 2 3; do \
        /app/backend/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('cl100k_base').encode('offline-check')" && exit 0; \
        sleep 2; \
    done; exit 1

COPY backend/alembic.ini ./backend/
COPY backend/migrations/ ./backend/migrations/
COPY backend/src/ ./backend/src/
RUN uv sync --project backend --frozen --no-dev

COPY --from=frontend-builder /build/frontend/dist /app/static

RUN groupadd --gid 10001 --system paperreed \
    && useradd --uid 10001 --gid paperreed --system --no-create-home --shell /usr/sbin/nologin paperreed \
    && mkdir -p /data \
    && chown -R paperreed:paperreed /app /data

ENV PATH="/app/backend/.venv/bin:${PATH}"

USER paperreed
EXPOSE 8000
CMD ["uvicorn", "paperreed.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
