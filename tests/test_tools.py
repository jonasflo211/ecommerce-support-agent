import json
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.executor import execute
from app.agent.tools import TOOLS, definitions
from app.db.models import (
    Comment,
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Product,
    Refund,
    RefundStatus,
    Ticket,
    TicketCategory,
    now,
)
from scripts.seed import seed


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _order(db: Session, status: OrderStatus, total: str = "100000.00") -> Order:
    """An order of our own with today's dates, so it doesn't depend on the seed's."""
    product = db.scalars(select(Product).where(Product.stock >= 2)).first()
    assert product is not None
    delivered = status in (OrderStatus.DELIVERED, OrderStatus.RETURNED)
    order = Order(customer_id=1, status=status, total=Decimal(total), shipping_address="Calle 1",
                  delivered_at=now() if delivered else None)
    order.items.append(OrderItem(product_id=product.id, quantity=2, unit_price=product.price))
    db.add(order)
    db.commit()
    return order


def _ticket_with_refund(db: Session) -> tuple[Ticket, Refund]:
    order = _order(db, OrderStatus.DELIVERED)
    ticket = Ticket(customer_id=1, order_id=order.id, subject="x", description="y", category=TicketCategory.REFUND)
    db.add(ticket)
    db.commit()
    refund = Refund(order_id=order.id, ticket_id=ticket.id, amount=Decimal("10.00"), reason="x")
    db.add(refund)
    db.commit()
    return ticket, refund


# ---------------------------------------------------------------- definitions


def test_definitions_are_valid_for_the_api() -> None:
    defs = definitions()
    assert len({d["name"] for d in defs}) == len(defs) == len(TOOLS)
    for d in defs:
        assert set(d) == {"name", "description", "input_schema"}
        assert len(d["description"]) > 40, f"{d['name']}: the description must say when to use it"
        schema = d["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert "title" not in json.dumps(schema)
        assert "$ref" not in json.dumps(schema)  # self-contained for local models


def test_amounts_travel_as_strings() -> None:
    schema = next(d for d in definitions() if d["name"] == "request_refund")["input_schema"]
    assert schema["properties"]["amount"]["type"] == "string"


# ---------------------------------------------------------------- input validation


def test_unknown_tool(db: Session) -> None:
    r = execute(db, "delete_everything", {})
    assert not r.ok
    assert "does not exist" in (r.error or "")


@pytest.mark.parametrize(("tool_input", "fragment"), [
    ({"order_id": 1, "amount": "abc", "reason": "x"}, "amount"),
    ({"order_id": 1, "amount": "10.999", "reason": "x"}, "amount"),
    ({"order_id": 1, "amount": "10.00"}, "reason"),
    ({"order_id": 1, "amount": "10.00", "reason": "x", "made_up": 1}, "made_up"),
])
def test_invalid_input_does_not_run(db: Session, tool_input: dict[str, Any], fragment: str) -> None:
    before = db.scalar(select(Refund.id).order_by(Refund.id.desc()))
    r = execute(db, "request_refund", tool_input)
    assert not r.ok
    assert fragment in (r.error or "")
    assert db.scalar(select(Refund.id).order_by(Refund.id.desc())) == before


def test_find_customer_requires_a_criterion(db: Session) -> None:
    assert not execute(db, "find_customer", {}).ok
    customer = db.get(Customer, 1)
    assert customer is not None
    r = execute(db, "find_customer", {"name": customer.name.split()[0].lower()})
    assert r.ok
    assert customer.id in [c["id"] for c in r.data]


# ---------------------------------------------------------------- confirmation


def test_unconfirmed_destructive_action_does_not_run(db: Session) -> None:
    order = _order(db, OrderStatus.PAID)
    r = execute(db, "cancel_order", {"order_id": order.id, "reason": "Se arrepintió"})
    assert r.pending_confirmation
    assert "pending_confirmation" in r.to_content()
    db.refresh(order)
    assert order.status == OrderStatus.PAID


def test_confirmed_destructive_action(db: Session) -> None:
    order = _order(db, OrderStatus.PAID)
    stock_before = order.items[0].product.stock
    r = execute(db, "cancel_order", {"order_id": order.id, "reason": "Se arrepintió"}, confirmed=True)
    assert r.ok
    assert r.data["status"] == "cancelled"
    assert order.items[0].product.stock == stock_before + 2


def test_refund_confirmation_depends_on_the_amount(db: Session) -> None:
    order = _order(db, OrderStatus.DELIVERED, total="900000.00")
    small = execute(db, "request_refund", {"order_id": order.id, "amount": "50000.00", "reason": "x"})
    assert small.ok
    assert small.data["amount"] == "50000.00"

    large = {"order_id": order.id, "amount": "600000.00", "reason": "x"}
    assert execute(db, "request_refund", large).pending_confirmation
    assert execute(db, "request_refund", large, confirmed=True).ok


# ---------------------------------------------------------------- rules through the tools


def test_rule_error_comes_back_as_a_message(db: Session) -> None:
    order = _order(db, OrderStatus.PAID)
    r = execute(db, "request_refund", {"order_id": order.id, "amount": "10.00", "reason": "x"})
    assert not r.ok
    assert "delivered" in json.loads(r.to_content())["error"]
    # The session is still usable after the error.
    assert execute(db, "get_order", {"order_id": order.id}).ok


def test_does_not_close_ticket_with_pending_refund_nor_comment(db: Session) -> None:
    ticket, _ = _ticket_with_refund(db)
    r = execute(db, "close_ticket", {"ticket_id": ticket.id, "resolution": "Listo"}, confirmed=True)
    assert not r.ok
    assert db.scalars(select(Comment).where(Comment.ticket_id == ticket.id)).all() == []


def test_rejecting_refund_comments_on_the_ticket(db: Session) -> None:
    ticket, refund = _ticket_with_refund(db)
    r = execute(db, "reject_refund", {"refund_id": refund.id, "reason": "Fuera de política"}, confirmed=True)
    assert r.ok
    assert refund.status == RefundStatus.REJECTED
    assert "Fuera de política" in ticket.comments[-1].content
    # With no pending refunds, it can be closed now.
    assert execute(db, "close_ticket", {"ticket_id": ticket.id, "resolution": "Rechazado"}, confirmed=True).ok


def test_get_order_reports_deadline_and_available_amount(db: Session) -> None:
    order = _order(db, OrderStatus.DELIVERED, total="300000.00")
    execute(db, "request_refund", {"order_id": order.id, "amount": "100000.00", "reason": "x"})

    r = execute(db, "get_order", {"order_id": order.id})
    assert r.ok
    assert r.data["available_for_refund"] == "200000.00"
    assert r.data["refundable_until"] is not None
    assert r.data["refundable_today"] is True
    assert r.data["items"][0]["product"]
    json.loads(r.to_content())  # serializable for the tool_result


def test_update_ticket_cannot_close(db: Session) -> None:
    ticket = db.scalars(select(Ticket)).first()
    assert ticket is not None
    r = execute(db, "update_ticket", {"ticket_id": ticket.id, "status": "closed"})
    assert not r.ok
