FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1

COPY --from=ghcr.io/astral-sh/uv:0.10.12 /uv /uvx /bin/

RUN groupadd --system --gid 1000 web \
    && useradd --system --gid 1000 --uid 1000 --create-home web

WORKDIR /app/

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-default-groups

COPY --chown=web:web alembic.ini ./
COPY --chown=web:web url_shortener ./url_shortener

ENV PATH="/app/.venv/bin:$PATH"

USER web

CMD ["python", "-m", "url_shortener"]
