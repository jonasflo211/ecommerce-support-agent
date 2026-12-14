# Support agent API. Dependencies installed with uv from uv.lock (exact versions).
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies first: this layer is reused as long as uv.lock doesn't change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
COPY scripts ./scripts
COPY evals ./evals

# No root privileges inside the container.
RUN useradd --create-home --uid 1000 support
USER support

EXPOSE 8000

# Create and seed the tables only if the database is empty, then start the API.
CMD ["sh", "-c", "python -m scripts.seed --if-empty && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
