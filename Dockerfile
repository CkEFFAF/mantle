FROM ghcr.io/astral-sh/uv:0.10.9@sha256:10902f58a1606787602f303954cea099626a4adb02acbac4c69920fe9d278f82 AS uv
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base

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
