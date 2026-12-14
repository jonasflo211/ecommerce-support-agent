# API del agente de soporte. Dependencias instaladas con uv desde uv.lock (versiones exactas).
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Primero solo las dependencias: esta capa se reutiliza mientras no cambie uv.lock.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
COPY scripts ./scripts
COPY evals ./evals

# Sin privilegios de root dentro del contenedor.
RUN useradd --create-home --uid 1000 soporte
USER soporte

EXPOSE 8000

# Crea y siembra las tablas solo si la base está vacía, luego levanta la API.
CMD ["sh", "-c", "python -m scripts.seed --si-vacia && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
