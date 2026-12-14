# E-commerce Support Agent

Proyecto de portafolio: agente autónomo en Python para el soporte de una tienda online. Recibe instrucciones en lenguaje natural, consulta la base de datos (clientes, productos, pedidos, tickets, reembolsos) y ejecuta acciones mediante tool calling (crear, actualizar y cerrar tickets, gestionar reembolsos), aplicando reglas de negocio, con log de auditoría y evaluación automática.

Repositorio: https://github.com/jonasflo211/ecommerce-support-agent

## Stack

- Python 3.12 con uv (usar `uv add` y `uv run`, nunca `pip` directo)
- FastAPI + Uvicorn, SQLAlchemy 2.0, Pydantic v2, pytest
- PostgreSQL en desarrollo (`docker compose up -d db`, driver psycopg 3); SQLite en memoria para los tests
- Configuración por `.env` (ver `.env.example`)
- Modelo del agente intercambiable (`AGENT_PROVIDER`): Ollama local y gratis (por defecto, `qwen2.5:3b`) o Claude (API de pago)

## Estructura

- `app/main.py`
- `app/db/` (base, sesión y modelos)
- `app/schemas/` (Pydantic: entrada Crear/Actualizar, salida Out)
- `app/routers/`
- `app/services/`
- `app/agent/`
- `tests/`
- `evals/` (casos y runner de evaluación: `uv run python -m evals.runner`; resultados en `evals/results/`, ignorados por git)
- `scripts/seed.py` (`uv run python -m scripts.seed`; `--if-empty` no borra datos) y `scripts/demo.py` (`uv run python -m scripts.demo`)
- Chat con el agente: `uv run python -m app.agent.cli` (con Ollama: `ollama serve` corriendo y el modelo descargado)
- `Dockerfile` y `docker-compose.yml` (db, api y ollama opcional con `--profile ollama`)
- `README.md` en inglés (portafolio)
- Idioma: código, BD, tools, prompt, API y README en inglés. En español: las respuestas del agente y los textos que ve el operador en el CLI/demo, las instrucciones de los casos de evaluación y los datos del seed (tienda colombiana)

## Reglas

- Tipado en todas las funciones
- Toda acción del agente se registra en la tabla `action_log`
- Las acciones destructivas requieren confirmación
- Los montos de dinero se manejan con `Decimal`, nunca con `float`
- Commits pequeños por funcionalidad
- Explícame brevemente cada cambio importante

## Plan

- [x] Fase 1: modelos + seed
- [x] Fase 2: API CRUD
- [x] Fase 3: tools del agente + reglas de negocio
- [x] Fase 4: loop del agente con tool calling
- [x] Fase 5: logs, confirmaciones, tests
- [x] Fase 6: evaluación automática del agente
- [x] Fase 7: README, demo, Docker
