"""Every agent action ends up in action_log and in the response, with its real status."""

from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agent import Agent
from app.agent.cli import _action_summary
from app.agent.providers.claude import ClaudeProvider
from app.db.models import ActionLog, Order, OrderItem, OrderStatus, Product, Ticket
from scripts.seed import seed
from tests.test_agent import FakeClient, response, text, tool


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _agent(db: Session, *responses: SimpleNamespace) -> Agent:
    return Agent(db, ClaudeProvider(client=cast(anthropic.Anthropic, FakeClient(*responses))))


def _paid_order(db: Session) -> Order:
    product = db.scalars(select(Product).where(Product.stock >= 1)).first()
    assert product is not None
    order = Order(customer_id=1, status=OrderStatus.PAID, total=product.price, shipping_address="Calle 1")
    order.items.append(OrderItem(product_id=product.id, quantity=1, unit_price=product.price))
    db.add(order)
    db.commit()
    return order


def _log(db: Session) -> list[ActionLog]:
    return list(db.scalars(select(ActionLog).order_by(ActionLog.id)))


def test_lookup_is_logged_with_its_instruction(db: Session) -> None:
    agent = _agent(db, response(tool("t1", "get_order", order_id=3)), response(text("ok")))
    r = agent.send("¿cómo va el pedido 3?")

    [log] = _log(db)
    assert (log.action, log.order_id, log.success, log.required_confirmation) == ("get_order", 3, True, False)
    assert log.parameters == {"order_id": 3}
    assert log.original_instruction == "¿cómo va el pedido 3?"
    assert [(a.name, a.status, a.modifies) for a in r.actions] == [("get_order", "executed", False)]


def test_failed_action_is_logged_as_unsuccessful(db: Session) -> None:
    agent = _agent(db, response(tool("t1", "get_order", order_id=99999)), response(text("no existe")))
    r = agent.send("pedido 99999")

    [log] = _log(db)
    assert log.success is False
    assert "does not exist" in (log.result or "")
    assert r.actions[0].status == "failed"


def test_confirmed_action_records_that_it_required_confirmation(db: Session) -> None:
    order = _paid_order(db)
    agent = _agent(db, response(tool("c1", "cancel_order", order_id=order.id, reason="x")),
                   response(text("Cancelado")))
    paused = agent.send(f"cancela el {order.id}")
    assert _log(db) == []  # nothing is logged while it waits for the decision

    r = agent.resolve({"c1": True})
    [log] = _log(db)
    assert (log.action, log.order_id, log.success, log.required_confirmation) == ("cancel_order", order.id, True, True)
    assert log.original_instruction == f"cancela el {order.id}"
    assert paused.actions == []
    assert [(a.status, a.required_confirmation) for a in r.actions] == [("executed", True)]


def test_rejected_action_is_logged_too(db: Session) -> None:
    order = _paid_order(db)
    agent = _agent(db, response(tool("c1", "cancel_order", order_id=order.id, reason="x")),
                   response(text("El pedido 7 ha sido cancelado.")))  # the model lies
    agent.send("cancela")
    r = agent.resolve({"c1": False})

    [log] = _log(db)
    assert (log.success, log.required_confirmation) == (False, True)
    assert (log.result or "").startswith("Rejected")
    # The CLI shows the system's truth, even if the model says otherwise.
    assert r.actions[0].status == "rejected"
    assert "⛔ rechazada: cancel_order" in _action_summary(r)


def test_rejection_by_new_instruction_keeps_the_previous_instruction(db: Session) -> None:
    order = _paid_order(db)
    agent = _agent(db, response(tool("c1", "cancel_order", order_id=order.id, reason="x")), response(text("ok")))
    agent.send("cancela el pedido")
    r = agent.send("mejor no")

    [log] = _log(db)
    assert log.original_instruction == "cancela el pedido"
    assert r.actions[0].status == "rejected"


def test_create_ticket_logs_the_new_ticket_id(db: Session) -> None:
    agent = _agent(db, response(tool("t1", "create_ticket", customer_id=1, subject="x", description="y",
                                     category="shipping")),
                   response(text("Creado")))
    agent.send("abre un ticket")
    [log] = _log(db)
    last = db.scalars(select(Ticket).order_by(Ticket.id.desc())).first()
    assert last is not None
    assert log.ticket_id == last.id


def test_summary_skips_successful_lookups(db: Session) -> None:
    agent = _agent(db, response(tool("t1", "get_order", order_id=1)), response(text("ok")))
    assert _action_summary(agent.send("pedido 1")) == ""


def test_audit_endpoint(client: TestClient, engine: Any) -> None:
    with Session(engine) as db:
        _agent(db, response(tool("a", "get_order", order_id=1), tool("b", "get_order", order_id=99999)),
               response(text("ok"))).send("revisa")

    everything = client.get("/actions").json()
    assert len(everything) == 2
    assert everything[0]["id"] > everything[1]["id"]  # most recent first
    failed = client.get("/actions", params={"success": False}).json()
    assert [a["order_id"] for a in failed] == [99999]
    assert failed[0]["original_instruction"] == "revisa"
