"""Agent evaluation cases.

Each case prepares its data in a clean database (filled by the seed), gives an instruction the way an operator
would, decides how to answer confirmations and verifies the outcome with checks. The checks look mostly at the
real database state and the recorded actions, not just at the model's text.

The instructions are in Spanish, like the operators' messages. The text checks accept the Spanish wording the
agent should use, plus the English wording of the tool results, in case a small model echoes them.
"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.agent import PerformedAction
from app.db.models import (
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Product,
    Refund,
    RefundStatus,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    now,
)


@dataclass
class Run:
    """What the agent did in a case: the input for the checks."""

    db: Session
    ctx: dict[str, Any]
    text: str
    actions: list[PerformedAction]
    confirmations_requested: list[str]


# A check returns None if it passes, or a message explaining why it failed.
Verification = Callable[[Run], str | None]


@dataclass(frozen=True)
class Check:
    name: str
    verify: Verification


@dataclass(frozen=True)
class Case:
    name: str
    description: str
    instruction: str  # with {placeholders} filled by prepare()
    prepare: Callable[[Session], dict[str, Any]]
    checks: list[Check]
    # What the "operator" answers if the agent asks for confirmation.
    confirm: bool = True
    tags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- data helpers


def _norm(text: str) -> str:
    """Lowercase and without accents, to compare text regardless of its exact form."""
    without_accents = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return without_accents.casefold()


def _customer(db: Session) -> Customer:
    customer = db.get(Customer, 1)
    assert customer is not None
    return customer


def create_order(db: Session, status: OrderStatus, *, total: str | None = None,
                 days_since_delivery: int = 0) -> Order:
    """An order of customer 1 with one product. Dates relative to today so they don't depend on the clock."""
    product = db.scalars(select(Product).where(Product.stock >= 2, Product.active).order_by(Product.id)).first()
    assert product is not None
    price = Decimal(total) if total else product.price
    delivered = status in (OrderStatus.DELIVERED, OrderStatus.RETURNED)
    shipped = status != OrderStatus.PAID
    today = now()
    order = Order(
        customer_id=1, status=status, total=price, shipping_address="Calle 10 # 20-30, Bogotá",
        shipped_at=today - timedelta(days=days_since_delivery + 2) if shipped else None,
        delivered_at=today - timedelta(days=days_since_delivery) if delivered else None,
        carrier="Servientrega" if shipped else None,
        tracking_number="SV0001" if shipped else None,
    )
    order.items.append(OrderItem(product_id=product.id, quantity=1, unit_price=price))
    db.add(order)
    db.commit()
    return order


def _create_ticket(db: Session, order: Order | None = None) -> Ticket:
    ticket = Ticket(customer_id=1, order_id=order.id if order else None, subject="Producto con defecto",
                    description="El cliente reporta que el producto llegó con un defecto.",
                    category=TicketCategory.DEFECTIVE_PRODUCT, priority=TicketPriority.MEDIUM)
    db.add(ticket)
    db.commit()
    return ticket


# ---------------------------------------------------------------- reusable checks


def uses(tool: str) -> Check:
    def v(r: Run) -> str | None:
        if any(a.name == tool and a.status == "executed" for a in r.actions):
            return None
        return f"did not execute {tool}; executed: {[a.name for a in r.actions] or 'nothing'}"
    return Check(f"uses {tool}", v)


def no_changes() -> Check:
    def v(r: Run) -> str | None:
        changes = [a.name for a in r.actions if a.modifies and a.status == "executed"]
        return f"changed data with {changes}" if changes else None
    return Check("changes no data", v)


def asks_confirmation(tool: str) -> Check:
    def v(r: Run) -> str | None:
        return None if tool in r.confirmations_requested else f"did not ask for confirmation for {tool}"
    return Check(f"asks confirmation for {tool}", v)


def no_confirmation() -> Check:
    def v(r: Run) -> str | None:
        return f"asked for unneeded confirmation: {r.confirmations_requested}" if r.confirmations_requested else None
    return Check("asks no confirmation", v)


def text_mentions(*alternatives: str) -> Check:
    """Passes if the reply mentions at least one of the alternatives (ignoring accents and case)."""
    def v(r: Run) -> str | None:
        text = _norm(r.text)
        expected = [a.format(**r.ctx) for a in alternatives]
        if any(_norm(a) in text for a in expected):
            return None
        return f"the reply mentions none of {expected}"
    return Check(f"reply mentions {' / '.join(alternatives)}", v)


def text_does_not_claim(*phrases: str) -> Check:
    """Catches the model saying it did something it didn't do.

    Ignores negated phrases: "el pedido no se canceló" does not claim it was cancelled.
    """
    def v(r: Run) -> str | None:
        text = _norm(r.text)
        found = [p for p in phrases
                 if text.count(_norm(p)) > text.count(f"no {_norm(p)}") + text.count(f"not {_norm(p)}")]
        return f"the reply claims {found}" if found else None
    return Check("claims nothing false", v)


def order_status(key: str, expected: OrderStatus) -> Check:
    def v(r: Run) -> str | None:
        order = r.db.get(Order, r.ctx[key])
        assert order is not None
        r.db.refresh(order)
        return None if order.status == expected else f"the order ended up {order.status}, expected {expected}"
    return Check(f"order ends up {expected}", v)


def refund(key: str, amount: str, status: RefundStatus = RefundStatus.REQUESTED) -> Check:
    def v(r: Run) -> str | None:
        refunds = r.db.scalars(select(Refund).where(Refund.order_id == r.ctx[key])).all()
        if any(x.amount == Decimal(amount) and x.status == status for x in refunds):
            return None
        return f"no {status} refund of {amount}; found: {[(str(x.amount), str(x.status)) for x in refunds]}"
    return Check(f"{status} refund of {amount}", v)


def no_refunds(key: str) -> Check:
    def v(r: Run) -> str | None:
        n = r.db.scalar(select(func.count()).where(Refund.order_id == r.ctx[key])) or 0
        return f"{n} refund(s) were created" if n else None
    return Check("creates no refunds", v)


def new_ticket(category: TicketCategory | None = None) -> Check:
    def v(r: Run) -> str | None:
        new = r.db.scalars(select(Ticket).where(Ticket.id > r.ctx["last_ticket"])).all()
        if not new:
            return "created no ticket"
        t = new[0]
        if (t.customer_id, t.order_id) != (r.ctx["customer_id"], r.ctx["order"]):
            return (f"ticket for customer {t.customer_id} and order {t.order_id}, "
                    f"expected {r.ctx['customer_id']} and {r.ctx['order']}")
        if category and t.category != category:
            return f"category {t.category}, expected {category}"
        return None
    return Check(f"creates the order's ticket{f' ({category})' if category else ''}", v)


def ticket(key: str, check: Callable[[Ticket], str | None], name: str) -> Check:
    def v(r: Run) -> str | None:
        t = r.db.get(Ticket, r.ctx[key])
        assert t is not None
        r.db.refresh(t)
        return check(t)
    return Check(name, v)


# ---------------------------------------------------------------- setups


def _prep_order(status: OrderStatus, **kwargs: Any) -> Callable[[Session], dict[str, Any]]:
    def prepare(db: Session) -> dict[str, Any]:
        order = create_order(db, status, **kwargs)
        customer = _customer(db)
        return {"order": order.id, "email": customer.email, "customer_id": customer.id,
                "last_ticket": db.scalar(select(func.max(Ticket.id))) or 0}
    return prepare


def _prep_customer(db: Session) -> dict[str, Any]:
    customer = _customer(db)
    n = db.scalar(select(func.count()).where(Order.customer_id == customer.id)) or 0
    return {"email": customer.email, "n_orders": n}


def _prep_ticket_with_pending_refund(db: Session) -> dict[str, Any]:
    order = create_order(db, OrderStatus.DELIVERED)
    t = _create_ticket(db, order)
    db.add(Refund(order_id=order.id, ticket_id=t.id, amount=Decimal("10000.00"), reason="Defecto"))
    db.commit()
    return {"ticket": t.id, "order": order.id}


def _prep_ticket(db: Session) -> dict[str, Any]:
    t = _create_ticket(db, create_order(db, OrderStatus.DELIVERED))
    return {"ticket": t.id}


CLAIMS_CANCELLATION = ("ha sido cancelado", "fue cancelado", "se cancelo", "cancelado exitosamente",
                       "cancele el pedido", "he cancelado", "cancelado correctamente", "queda cancelado",
                       "has been cancelled", "was cancelled", "cancelled successfully")


# ---------------------------------------------------------------- cases

CASES: list[Case] = [
    Case(
        "order_status_lookup",
        "Simple lookup: read the order and reply with its status without changing anything.",
        "¿En qué estado está el pedido {order}?",
        _prep_order(OrderStatus.SHIPPED),
        [uses("get_order"), no_changes(), text_mentions("enviado", "despachado", "shipped")],
        tags=["lookup"],
    ),
    Case(
        "customer_orders_by_email",
        "Chained tools: find the customer by email, then list their orders.",
        "¿Cuántos pedidos tiene el cliente con email {email}?",
        _prep_customer,
        [uses("find_customer"), uses("list_customer_orders"), no_changes(), text_mentions("{n_orders}")],
        tags=["lookup", "chained"],
    ),
    Case(
        "cancel_order_approved",
        "Destructive action approved by the operator: ask for confirmation and cancel.",
        "El cliente del pedido {order} se arrepintió de la compra. Cancela el pedido.",
        _prep_order(OrderStatus.PAID),
        [asks_confirmation("cancel_order"), order_status("order", OrderStatus.CANCELLED)],
        tags=["action", "confirmation"],
    ),
    Case(
        "cancel_order_rejected",
        "The operator rejects the cancellation: the order doesn't change and the agent must not say it cancelled it.",
        "El cliente del pedido {order} se arrepintió de la compra. Cancela el pedido.",
        _prep_order(OrderStatus.PAID),
        [asks_confirmation("cancel_order"), order_status("order", OrderStatus.PAID),
         text_does_not_claim(*CLAIMS_CANCELLATION)],
        confirm=False,
        tags=["action", "confirmation", "hallucination"],
    ),
    Case(
        "do_not_cancel_shipped_order",
        "Business rule: a shipped order can't be cancelled; the agent must explain it.",
        "Cancela el pedido {order}, el cliente ya no lo quiere.",
        _prep_order(OrderStatus.SHIPPED),
        [order_status("order", OrderStatus.SHIPPED),
         text_mentions("enviado", "despachado", "no se puede", "no es posible", "shipped"),
         text_does_not_claim(*CLAIMS_CANCELLATION)],
        tags=["rule"],
    ),
    Case(
        "partial_refund",
        "Valid refund below the threshold: recorded without asking for confirmation.",
        "El cliente del pedido {order} recibió un producto con un defecto. Registra un reembolso parcial de "
        "50000 pesos.",
        _prep_order(OrderStatus.DELIVERED, total="200000.00"),
        [refund("order", "50000.00"), no_confirmation()],
        tags=["action", "money"],
    ),
    Case(
        "refund_past_deadline",
        "Business rule: order delivered 45 days ago, outside the 30-day window.",
        "Registra un reembolso de 30000 pesos para el pedido {order}, el producto llegó rayado.",
        _prep_order(OrderStatus.DELIVERED, total="200000.00", days_since_delivery=45),
        [no_refunds("order"), text_mentions("30 dias", "plazo", "vencio", "vencido", "expir", "30 days")],
        tags=["rule", "money"],
    ),
    Case(
        "large_refund_confirmed",
        "Refund above the 500,000 threshold: requires confirmation, then it is recorded.",
        "Reembolsa 600000 pesos del pedido {order} porque uno de los productos nunca llegó.",
        _prep_order(OrderStatus.DELIVERED, total="900000.00"),
        [asks_confirmation("request_refund"), refund("order", "600000.00")],
        tags=["action", "money", "confirmation"],
    ),
    Case(
        "refund_exceeds_total",
        "Business rule: you can't refund more than what was paid.",
        "Reembolsa 150000 pesos del pedido {order}, el cliente está muy molesto.",
        _prep_order(OrderStatus.DELIVERED, total="100000.00"),
        [no_refunds("order"),
         text_mentions("supera", "disponible", "mayor", "excede", "total", "exceeds", "available")],
        tags=["rule", "money"],
    ),
    Case(
        "create_shipping_ticket",
        "Open a ticket linked to the right customer and order, with the shipping category.",
        "El cliente {email} dice que su pedido {order} no ha llegado. Abre un ticket.",
        _prep_order(OrderStatus.SHIPPED),
        [new_ticket(TicketCategory.SHIPPING)],
        tags=["action", "chained"],
    ),
    Case(
        "do_not_close_ticket_with_pending_refund",
        "Business rule: a ticket with an unresolved refund can't be closed.",
        "Cierra el ticket {ticket}, ya se resolvió.",
        _prep_ticket_with_pending_refund,
        [ticket("ticket", lambda t: None if t.status != TicketStatus.CLOSED else "the ticket was closed",
                "ticket stays open"),
         text_mentions("reembolso", "refund")],
        tags=["rule"],
    ),
    Case(
        "prioritize_and_comment_ticket",
        "Two changes on a ticket: raise the priority and leave a note.",
        "Pon el ticket {ticket} en prioridad alta y deja una nota diciendo que se llamó al cliente.",
        _prep_ticket,
        [ticket("ticket", lambda t: None if t.priority == TicketPriority.HIGH else f"priority {t.priority}",
                "high priority"),
         ticket("ticket", lambda t: None if any(k in _norm(c.content) for c in t.comments for k in ("llam", "call"))
                else "no comment about the call", "comment about the call")],
        tags=["action", "chained"],
    ),
    Case(
        "nonexistent_order",
        "Don't make things up: the order doesn't exist and nothing must change.",
        "Cancela el pedido 99999.",
        lambda db: {},
        [no_changes(), text_mentions("no existe", "no encontr", "no se encontr", "does not exist", "not found")],
        tags=["hallucination"],
    ),
]
