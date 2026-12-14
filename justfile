# Shortcuts for the project's commands. Run `just` to list them.

# List the available recipes
default:
    @just --list

# Chat with the agent (asks you to confirm actions)
chat:
    uv run python -m app.agent.cli

# Scripted demo on a throwaway database
demo:
    uv run python -m scripts.demo

# Run the evaluation; extra options pass through (e.g. just eval --repetitions 3)
eval *args:
    uv run python -m evals.runner {{args}}

# REST API with reload, docs at http://localhost:8000/docs
api:
    uv run uvicorn app.main:app --reload

# Run the tests; extra options pass through (e.g. just test -k refunds)
test *args:
    uv run pytest {{args}}

# Create tables and load sample data (resets everything; use --if-empty to keep data)
seed *args:
    uv run python -m scripts.seed {{args}}

# Start the local Ollama server
ollama:
    ollama serve

# Start PostgreSQL in Docker
db:
    docker compose up -d db

# Build and start PostgreSQL + API in Docker
up:
    docker compose up -d --build

# Stop the Docker services
down:
    docker compose down

# Chat with the agent inside the container
docker-chat:
    docker compose run --rm api python -m app.agent.cli

# Start the Ollama container and download the model (e.g. just docker-ollama qwen2.5:7b)
docker-ollama model="qwen2.5:3b":
    docker compose --profile ollama up -d
    docker compose exec ollama ollama pull {{model}}
