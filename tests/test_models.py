from collections.abc import Callable
from decimal import Decimal

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    ActionLog,
    Comment,
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Product,
    Refund,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from scripts.seed import seed


def _order(customer: Customer | None = None) -> Order:
    product = Product(sku="SKU-1", name="Prod", category="x", price=Decimal("10000.50"), stock=5)
    order = Order(customer=customer or Customer(name="T", email="t@t.co"), total=Decimal("20001.00"),
                  shipping_address="Calle 1")
    order.items.append(OrderItem(product=product, quantity=2, unit_price=product.price))
    return order


def test_ticket_defaults(session: Session) -> None:
    ticket = Ticket(subject="X", description="Y", category=TicketCategory.OTHER, customer=Customer(name="T", email="t@t.co"))
    session.add(ticket)
    session.commit()

    assert ticket.status == TicketStatus.OPEN
    assert ticket.priority == TicketPriority.MEDIUM
    assert ticket.order is None
    assert ticket.closed_at is None


def test_order_with_items_and_exact_money(session: Session) -> None:
    order = _order()
    session.add(order)
    session.commit()
    session.expire_all()

    stored = session.get(Order, order.id)
    assert stored is not None
    assert stored.status == OrderStatus.PENDING_PAYMENT
    assert stored.items[0].subtotal == Decimal("20001.00")
    assert isinstance(stored.total, Decimal)


def test_deleting_ticket_deletes_its_comments(session: Session) -> None:
    ticket = Ticket(subject="X", description="Y", category=TicketCategory.OTHER, customer=Customer(name="T", email="t@t.co"))
    ticket.comments.append(Comment(author="a", content="c"))
    session.add(ticket)
    session.commit()

    session.delete(ticket)
    session.commit()
    assert session.scalar(select(func.count(Comment.id))) == 0


def test_ticket_requires_existing_customer(session: Session) -> None:
    session.add(Ticket(subject="X", description="Y", category=TicketCategory.OTHER, customer_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "make",
    [
        lambda: Product(sku="S", name="N", category="c", price=Decimal("-1")),
        lambda: Product(sku="S", name="N", category="c", price=Decimal("1"), stock=-1),
        lambda: Refund(order=_order(), amount=Decimal("0"), reason="x"),
    ],
    ids=["negative_price", "negative_stock", "zero_refund"],
)
def test_business_constraints(session: Session, make: Callable[[], Base]) -> None:
    session.add(make())
    with pytest.raises(IntegrityError):
        session.commit()


def test_action_log_stores_json_parameters(session: Session) -> None:
    session.add(ActionLog(action="close_ticket", ticket_id=1, parameters={"reason": "resolved"}))
    session.commit()
    log = session.scalars(select(ActionLog)).one()
    assert log.parameters == {"reason": "resolved"}
    assert log.success is True


def test_seed_is_consistent(session: Session) -> None:
    seed(session, n_orders=30, n_tickets=20)

    assert session.scalar(select(func.count(Order.id))) == 30
    assert session.scalar(select(func.count(Ticket.id))) == 20

    for o in session.scalars(select(Order)):
        assert o.total == sum((i.subtotal for i in o.items), Decimal(0))
        shipped = o.status in (OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.RETURNED)
        assert (o.tracking_number is not None) == shipped
        assert (o.delivered_at is not None) == (o.status in (OrderStatus.DELIVERED, OrderStatus.RETURNED))
        assert (len(o.refunds) == 1) == (o.status == OrderStatus.RETURNED)

    for t in session.scalars(select(Ticket)):
        assert (t.closed_at is not None) == (t.status == TicketStatus.CLOSED)
        assert (t.assigned_to is None) == (t.status == TicketStatus.OPEN)
        if t.order is not None:
            assert t.order.customer_id == t.customer_id
            assert t.created_at > t.order.created_at


def test_seed_is_deterministic(engine: Engine) -> None:
    def snapshot() -> list[tuple[object, ...]]:
        with Session(engine) as s:
            seed(s, n_orders=15, n_tickets=10)
            rows = [(t.subject, t.status, t.order_id) for t in s.scalars(select(Ticket).order_by(Ticket.id))]
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        return rows

    assert snapshot() == snapshot()


def test_seed_if_empty_deletes_nothing(engine: Engine) -> None:
    from scripts.seed import seed_if_empty

    assert seed_if_empty(engine) is True
    with Session(engine) as s:
        s.add(Customer(name="Nuevo", email="nuevo@test.co"))
        s.commit()
        total = s.scalar(select(func.count()).select_from(Customer))

    assert seed_if_empty(engine) is False  # there is data already: it neither seeds nor deletes
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Customer)) == total
