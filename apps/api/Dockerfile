# The API. Built from the repository root, because it serves files from outside
# apps/api: the released models, the committed reports and the policy.
#   docker build -f apps/api/Dockerfile -t driftline-api .
#   docker run driftline-api                                    # API on port 8000
#   docker run driftline-api python -m driftline.sim.world seed # load the replay (see docs/RUNBOOK.md)
#
# The image keeps the repository's layout under /srv, so every default path
# (ml/models, ml/reports, config, the recorded replays) works as in a checkout.

FROM python:3.13-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /srv/apps/api
# Dependencies first, so code changes do not reinstall them. No development tools.
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --locked --no-install-project --no-default-groups
COPY apps/api/src ./src
RUN uv sync --locked --no-default-groups

FROM python:3.13-slim-trixie
LABEL org.opencontainers.image.source="https://github.com/richajoshi66/driftline"
# Security fixes released since the base image was built.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
# The app runs from its own virtual environment and never installs at runtime.
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
RUN useradd --create-home --uid 10001 driftline
WORKDIR /srv/apps/api
COPY --from=build /srv/apps/api/.venv ./.venv
COPY apps/api/pyproject.toml apps/api/alembic.ini ./
COPY apps/api/src ./src
COPY apps/api/migrations ./migrations
COPY apps/api/scripts/download_olist.py ./scripts/
COPY apps/api/evals/agent/replays ./evals/agent/replays
COPY config /srv/config
COPY ml/models /srv/ml/models
COPY ml/reports /srv/ml/reports
# Writable: the downloaded data for seeding, and recordings in record mode.
RUN mkdir -p /srv/data/raw /srv/evals/cassettes && chown -R driftline /srv/data /srv/evals
ENV PATH="/srv/apps/api/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DRIFTLINE_ENV=production
USER driftline
EXPOSE 8000
# Migrations run on start; they are idempotent and take a lock.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn driftline.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
