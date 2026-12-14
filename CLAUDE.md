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
- [x] Fase 7: README, demo, Docker (Docker escrito pero sin probar: no hay Docker en esta WSL)

## Pendientes

- [ ] **Probar Docker y PostgreSQL** (lo más importante: el README da instrucciones de Docker que aún no se han probado)
  - Activar en Docker Desktop: Settings → Resources → WSL Integration, para esta distro
  - `docker compose up -d db`, luego `uv run python -m scripts.seed` con el `DATABASE_URL` de PostgreSQL de `.env.example`
  - `docker compose up -d --build` y revisar que la API responda en http://localhost:8000/docs
  - Probar el perfil de Ollama: `docker compose --profile ollama up -d` y `docker compose exec ollama ollama pull qwen2.5:3b`
  - Quitar la nota "sin probar" de la Fase 7 cuando funcione
- [ ] **Evaluar `qwen2.5:7b` en el PC de la RTX 3050** (servidor de Ollama por red)
  - En ese PC: instalar Ollama para Windows, activar "Expose Ollama to the network" (o la variable `OLLAMA_HOST=0.0.0.0`), `ollama pull qwen2.5:7b` y permitir el puerto 11434 solo en redes privadas
  - En este equipo, en `.env`: `OLLAMA_HOST=http://<IP-del-PC>:11434` y `AGENT_MODEL=qwen2.5:7b`
  - `uv run python -m evals.runner` y actualizar la tabla "Evaluation" del README (línea base: `qwen2.5:3b` en CPU, 8/13, medida antes de pasar el código a inglés: hay que volver a medirla)
  - Volver a correr `uv run python -m scripts.demo`: con el 3B la demo no llega a mostrar confirmaciones
- [ ] **Ajustar el system prompt (`app/agent/prompt.py`) para modelos pequeños**, midiendo cada cambio con `evals.runner`
  - Fallas vistas con el 3B: anuncia el siguiente paso y se detiene; inventa IDs (cliente 12345) en vez de buscarlos; pide aprobación por texto en vez de llamar la tool; mezcla parámetros de dos tools; confunde "el cliente del pedido 41" con "el cliente 41"
  - Usar `--repetitions 3` para no confundir el azar con una mejora

Notas para retomar:
- Ollama está instalado sin sudo en `~/.local/ollama` (binario en `~/.local/bin/ollama`); iniciarlo con `ollama serve`.
- Este equipo es un HP ProBook (Core Ultra 7 155U, sin GPU dedicada): el modelo corre solo en CPU.
