"""Console chat with the agent: `uv run python -m app.agent.cli`.

The model provider is chosen in .env (AGENT_PROVIDER=ollama | claude).
Actions that require confirmation are shown and approved or rejected one by one.
The operator works in Spanish, so the console text is in Spanish.
"""

import json

from app.agent.agent import Agent, AgentResponse
from app.agent.providers import ProviderError, create_provider
from app.db.session import SessionLocal

STATUS_LABELS = {"executed": "✅ ejecutada", "failed": "❌ fallida", "rejected": "⛔ rechazada"}


def _confirm(response: AgentResponse) -> dict[str, bool]:
    decisions: dict[str, bool] = {}
    for p in response.pending:
        print(f"\n⚠️  El agente quiere ejecutar: {p.name}")
        print(json.dumps(p.input, ensure_ascii=False, indent=2))
        decisions[p.tool_use_id] = input("¿Confirmas? [s/N] ").strip().lower() in {"s", "si", "sí", "y", "yes"}
    return decisions


def _action_summary(response: AgentResponse) -> str:
    """The turn's real actions, according to the system. This is the source of truth, not the model's text."""
    lines = []
    for a in response.actions:
        if not a.modifies and a.status == "executed":
            continue  # successful lookups change nothing: no need to list them
        line = f"  {STATUS_LABELS[a.status]}: {a.name}"
        if a.detail:
            line += f" ({a.detail})"
        lines.append(line)
    return "\n".join(["Acciones registradas:", *lines]) if lines else ""


def main() -> None:
    provider = create_provider()
    print(f"Agente de soporte ({provider.name}: {provider.model}). Escribe una instrucción (o 'salir').")
    with SessionLocal() as db:
        agent = Agent(db, provider)
        while True:
            try:
                text = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in {"salir", "exit", "quit"}:
                break
            if not text:
                continue
            try:
                response = agent.send(text)
                while response.awaiting_confirmation:
                    if response.text:
                        print(f"\n{response.text}")
                    response = agent.resolve(_confirm(response))
            except ProviderError as exc:
                print(f"\n❌ {exc}")
                continue
            print(f"\n{response.text}")
            if summary := _action_summary(response):
                print(f"\n{summary}")


if __name__ == "__main__":
    main()
