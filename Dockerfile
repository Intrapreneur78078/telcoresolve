# One image, two services: the API (default command) and the console (command overridden).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# uv: the same tool and lock file as on your laptop -> identical library versions
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# 1) dependencies first: this layer is cached and only rebuilt when the lock file changes
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) then the code and the small data files the app reads at runtime
COPY app ./app
COPY console ./console
COPY prompts ./prompts
COPY data/complaints_sample.jsonl data/scenarios.json ./data/
COPY knowledge/internal ./knowledge/internal
COPY start.sh ./start.sh
RUN uv sync --frozen --no-dev

# run as a normal user, not root
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

ENV PATH="/app/.venv/bin:$PATH" PORT=8000
EXPOSE 8000
# start.sh runs the API by default, or the console when APP_ROLE=console (see render.yaml).
CMD ["sh", "start.sh"]
