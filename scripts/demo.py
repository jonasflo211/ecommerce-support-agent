"""Agent demo: a short support story with confirmations and the audit log at the end.

    uv run python -m scripts.demo

Uses the provider from .env (Ollama by default) and an in-memory SQLite database: it doesn't touch your data.
The "operator" approves the cancellation and rejects the large refund, to show both paths.
The operator's lines are in Spanish, like the store's operators.
"""

import json
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agent import Agent, AgentResponse
from app.agent.cli import _action_summary
from app.agent.providers import ProviderError, create_provider
from app.db.base import Base
from app.db.models import ActionLog, Order, OrderStatus
from app.db.session import create_db_engine
from evals.cases import create_order
from scripts.seed import seed

GRAY, BOLD, RESET = "\033[90m", "\033[1m", "\033[0m"


def _step(agent: Agent, instruction: str, approve: bool) -> None:
    print(f"\n{BOLD}👤 Operador:{RESET} {instruction}")
    start = time.perf_counter()
    r: AgentResponse = agent.send(instruction)
    while r.awaiting_confirmation:
        for p in r.pending:
            print(f"\n⚠️  El agente pide confirmación para {BOLD}{p.name}{RESET} "
                  f"{json.dumps(p.input, ensure_ascii=False)}")
            print(f"{BOLD}👤 Operador:{RESET} {'Sí, adelante.' if approve else 'No, no lo apruebo.'}")
        r = agent.resolve({p.tool_use_id: approve for p in r.pending})
    print(f"\n{BOLD}🤖 Agente:{RESET} {r.text}")
    if summary := _action_summary(r):
        print(f"\n{summary}")
    print(f"{GRAY}({time.perf_counter() - start:.0f} s){RESET}")


def main() -> None:
    provider = create_provider()
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed(db)
        shipped = db.scalars(select(Order).where(Order.status == OrderStatus.SHIPPED)).first()
        assert shipped is not None
        paid = create_order(db, OrderStatus.PAID)
        delivered = create_order(db, OrderStatus.DELIVERED, total="900000.00")

        print(f"{BOLD}Support agent demo{RESET} — model {provider.name}:{provider.model}")
        agent = Agent(db, provider)
        try:
            _step(agent, f"¿En qué estado está el pedido {shipped.id} y con qué transportadora va?", approve=True)
            _step(agent, f"El cliente del pedido {paid.id} se arrepintió de la compra. Cancélalo.", approve=True)
            _step(agent, f"Reembolsa 600000 pesos del pedido {delivered.id}, un producto nunca llegó.", approve=False)
        except ProviderError as exc:
            print(f"\n❌ {exc}")
            return

        print(f"\n{BOLD}📋 Audit log (action_log){RESET}")
        for log in db.scalars(select(ActionLog).order_by(ActionLog.id)):
            status = "✅" if log.success else "❌"
            confirmation = " · confirmed by the operator" if log.required_confirmation else ""
            print(f"  {status} {log.action} {json.dumps(log.parameters, ensure_ascii=False)}{confirmation}")
    engine.dispose()


if __name__ == "__main__":
    main()
