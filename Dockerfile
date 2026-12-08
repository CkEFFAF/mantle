FROM ghcr.io/astral-sh/uv:0.10.9 AS uv
FROM python:3.12-slim

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --no-editable \
    && useradd --system --home-dir /app mantle \
    && install -o mantle -g mantle -d /var/lib/mantle/storage
COPY alembic.ini ./
COPY migrations/ migrations/
USER mantle
CMD ["mantle-server"]
