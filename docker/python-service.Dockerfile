# One image for every Python service in the workspace.
#
# Build args:
#   SERVICE     - workspace path, e.g. "core" or "clients/customer-bff"
#   APP_MODULE  - uvicorn import string, e.g. "main:app"
#   APP_PORT    - port uvicorn listens on
#
# The whole workspace is copied so `uv sync --all-packages` can install
# editable workspace members and resolve the shared lockfile.

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY . .
RUN uv sync --frozen --no-dev --all-packages

ARG SERVICE=core
ARG APP_MODULE=main:app
ARG APP_PORT=8000

ENV SERVICE=${SERVICE} \
    APP_MODULE=${APP_MODULE} \
    APP_PORT=${APP_PORT} \
    PYTHONPATH=/app/${SERVICE}/src

WORKDIR /app/${SERVICE}

EXPOSE ${APP_PORT}

CMD ["sh", "-c", "uv run --no-sync uvicorn ${APP_MODULE} --host 0.0.0.0 --port ${APP_PORT}"]
