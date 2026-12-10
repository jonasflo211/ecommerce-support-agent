# Agente Soporte

Proyecto de portafolio: agente autónomo en Python que recibe instrucciones en lenguaje natural, consulta una base de datos de soporte técnico y ejecuta acciones (crear, actualizar, cerrar tickets).

## Stack

- Python 3.12 con uv (usar `uv add` y `uv run`, nunca `pip` directo)
- FastAPI + Uvicorn, SQLAlchemy 2.0, Pydantic v2, SQLite en desarrollo, pytest

## Estructura

- `app/main.py`
- `app/db/`
- `app/routers/`
- `app/services/`
- `app/agent/`
- `tests/`
- `scripts/seed.py`

## Reglas

- Tipado en todas las funciones
- Toda acción del agente se registra en la tabla `acciones_log`
- Las acciones destructivas requieren confirmación
- Commits pequeños por funcionalidad
- Explícame brevemente cada cambio importante

## Plan

- [x] Fase 1: modelos + seed
- [ ] Fase 2: API CRUD
- [ ] Fase 3: tools del agente
- [ ] Fase 4: loop del agente con tool calling
- [ ] Fase 5: logs, confirmaciones, tests
- [ ] Fase 6: README, demo, Docker
