"""Pure business rules: no database and no real clock."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.db.models import Order, OrderStatus
from app.services import BusinessRuleError
from app.services.rules import (
    refund_requires_confirmation,
    validate_order_transition,
    validate_refundable,
    validate_ticket_closure,
)

DELIVERY = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def _order(status: OrderStatus, delivered_at: datetime | None = DELIVERY) -> Order:
    return Order(id=1, status=status, delivered_at=delivered_at, total=Decimal("100.00"))


@pytest.mark.parametrize(("current", "new"), [
    (OrderStatus.PENDING_PAYMENT, OrderStatus.PAID),
    (OrderStatus.PAID, OrderStatus.CANCELLED),
    (OrderStatus.SHIPPED, OrderStatus.DELIVERED),
    (OrderStatus.DELIVERED, OrderStatus.RETURNED),
    (OrderStatus.SHIPPED, OrderStatus.SHIPPED),  # no change
])
def test_valid_transitions(current: OrderStatus, new: OrderStatus) -> None:
    validate_order_transition(current, new)


@pytest.mark.parametrize(("current", "new"), [
    (OrderStatus.SHIPPED, OrderStatus.CANCELLED),  # already left the warehouse
    (OrderStatus.PENDING_PAYMENT, OrderStatus.SHIPPED),  # skips payment
    (OrderStatus.DELIVERED, OrderStatus.PAID),  # goes backwards
    (OrderStatus.CANCELLED, OrderStatus.PAID),  # final status
])
def test_invalid_transitions(current: OrderStatus, new: OrderStatus) -> None:
    with pytest.raises(BusinessRuleError):
        validate_order_transition(current, new)


def test_refund_inside_and_outside_the_window() -> None:
    validate_refundable(_order(OrderStatus.DELIVERED), today=DELIVERY + timedelta(days=30))
    with pytest.raises(BusinessRuleError, match="expired"):
        validate_refundable(_order(OrderStatus.DELIVERED), today=DELIVERY + timedelta(days=30, seconds=1))


def test_refund_accepts_date_without_timezone() -> None:
    # SQLite returns dates without tzinfo; comparing them must not blow up.
    order = _order(OrderStatus.DELIVERED, delivered_at=DELIVERY.replace(tzinfo=None))
    validate_refundable(order, today=DELIVERY + timedelta(days=1))


@pytest.mark.parametrize("status", [OrderStatus.PAID, OrderStatus.SHIPPED, OrderStatus.CANCELLED])
def test_only_delivered_orders_are_refunded(status: OrderStatus) -> None:
    with pytest.raises(BusinessRuleError, match="delivered"):
        validate_refundable(_order(status), today=DELIVERY)


def test_confirmation_threshold() -> None:
    assert not refund_requires_confirmation(Decimal("500000.00"))
    assert refund_requires_confirmation(Decimal("500000.01"))


def test_ticket_closure() -> None:
    validate_ticket_closure(1, pending_refunds=0)
    with pytest.raises(BusinessRuleError, match="unresolved"):
        validate_ticket_closure(1, pending_refunds=2)
