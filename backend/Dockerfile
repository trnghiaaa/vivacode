FROM python:3.12-slim AS base

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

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

CMD ["uvicorn", "vivacode.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "/app/src"]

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

CMD ["sh", "-c", "alembic upgrade head && uvicorn vivacode.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
