FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock README.md ./
COPY packages/mantle-protocol/ packages/mantle-protocol/
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --no-editable \
    && useradd --system --home-dir /app mantle \
    && install -o mantle -g mantle -d /var/lib/mantle/storage \
    && install -m 0700 -o mantle -g mantle -d /run/mantle-embed \
    && install -m 0700 -d /run/mantle-secret-sources
COPY alembic.ini ./
COPY migrations/ migrations/
COPY docker/server-entrypoint.py ./

FROM base AS embedding
RUN uv sync --frozen --no-dev --no-editable --extra embed
USER mantle
ENTRYPOINT ["mantle-embed"]

FROM base AS app
USER mantle
CMD ["mantle-server"]
