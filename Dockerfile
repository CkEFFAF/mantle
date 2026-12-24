FROM ghcr.io/astral-sh/uv:0.10.9@sha256:10902f58a1606787602f303954cea099626a4adb02acbac4c69920fe9d278f82 AS uv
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
COPY packages/mantle-visuals/skill/SKILL.md packages/mantle-visuals/skill/BOT.md packages/mantle-visuals/skill/
COPY packages/mantle-visuals/src/check.js packages/mantle-visuals/src/visuals.js packages/mantle-visuals/src/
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

FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS visual-runtime

FROM base AS app
COPY --from=visual-runtime /usr/local/bin/node /usr/local/bin/node
USER mantle
# Exercise the packaged renderer with the same runtime and permissions as the service.
RUN python -I - <<'PY'
import asyncio
from mantle.learning.visual_checker import check_frames
asyncio.run(check_frames(
    {"components": [{"id": "box", "type": "box"}], "steps": [{"say": "Start"}]},
    {"what": "Box", "legend": [["q", "Q"]], "steps": ["Start"], "myths": ["A", "B"],
     "remember": "One", "quiz": {"q": "Count?", "a": "1"}},
))
PY
CMD ["mantle-server"]
