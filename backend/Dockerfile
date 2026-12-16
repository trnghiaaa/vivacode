FROM python:3.12-slim AS base

# git is required at runtime to clone student repos and run git blame (M3/M4).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /uvx /bin/

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

FROM base AS dev

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY prompts ./prompts
COPY seed ./seed
COPY src ./src
COPY tests ./tests
RUN uv sync --frozen

EXPOSE 8000

# Every laptop starts from the same database: apply the migrations, then create the
# shared demo accounts (python -m vivacode.seed prints them in the backend log), then
# start the dev server. Both steps are safe to repeat on every start. A failed migration
# stops the start, but the seed never does: with --on-start it prints a warning and exits
# 0 outside a local setup or when seeding fails, and the || catches anything that stops
# it before that (an import error, say).
CMD ["sh", "-c", "alembic upgrade head && { python -m vivacode.seed --on-start || echo 'Seed skipped, see the error above'; } && exec uvicorn vivacode.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir /app/src"]

FROM base AS prod

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY prompts ./prompts
COPY seed ./seed
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

RUN addgroup --system app \
    && adduser --system --ingroup app --home /home/app app \
    && chown -R app:app /app

USER app

ENV PORT=8000

EXPOSE 8000

# Startup migrations are safe here because we run a single instance with one worker,
# so only one process migrates at a time. A failed migration stops the container, so
# the deploy fails its health check and the old version keeps serving. Because the old
# and new versions overlap briefly during a deploy, every migration must stay backward
# compatible with the previous version (add columns; do not drop or rename in one step).
# Move `alembic upgrade head` to Render's pre-deploy command if we ever run more than one instance.
CMD ["sh", "-c", "alembic upgrade head && uvicorn vivacode.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
