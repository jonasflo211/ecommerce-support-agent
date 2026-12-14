"""Store business rules. Pure functions: they take data and raise BusinessRuleError when a rule is broken."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.db.models import Order, OrderStatus, now
from app.services import BusinessRuleError

# Orders only move forward; cancelled and returned are final statuses.
ORDER_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.PAID, OrderStatus.CANCELLED},
    OrderStatus.PAID: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: {OrderStatus.RETURNED},
    OrderStatus.CANCELLED: set(),
    OrderStatus.RETURNED: set(),
}

REFUNDABLE_STATUSES = {OrderStatus.DELIVERED, OrderStatus.RETURNED}
REFUND_WINDOW_DAYS = 30
# Refunds above this amount need human confirmation before they are requested.
REFUND_CONFIRMATION_THRESHOLD = Decimal("500000.00")


def _with_timezone(moment: datetime) -> datetime:
    # SQLite returns dates without a timezone; all of them are stored in UTC.
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def validate_order_transition(current: OrderStatus, new: OrderStatus) -> None:
    if new == current:
        return
    if new not in ORDER_TRANSITIONS[current]:
        allowed = ", ".join(sorted(ORDER_TRANSITIONS[current])) or "none (final status)"
        raise BusinessRuleError(f"An order that is {current} cannot move to {new}. Allowed statuses: {allowed}")


def refund_deadline(order: Order) -> datetime | None:
    """Last moment the order can be refunded; None if it has not been delivered yet."""
    if order.delivered_at is None:
        return None
    return _with_timezone(order.delivered_at) + timedelta(days=REFUND_WINDOW_DAYS)


def validate_refundable(order: Order, today: datetime | None = None) -> None:
    """Only delivered orders can be refunded, within 30 days of delivery."""
    if order.status not in REFUNDABLE_STATUSES:
        raise BusinessRuleError(f"Order {order.id} is {order.status}; only delivered orders can be refunded")
    deadline = refund_deadline(order)
    if deadline is None:
        raise BusinessRuleError(f"Order {order.id} has no recorded delivery date")
    if _with_timezone(today or now()) > deadline:
        raise BusinessRuleError(
            f"The refund window for order {order.id} expired on {deadline:%Y-%m-%d} "
            f"({REFUND_WINDOW_DAYS} days after delivery)"
        )


def refund_requires_confirmation(amount: Decimal) -> bool:
    return amount > REFUND_CONFIRMATION_THRESHOLD


def validate_ticket_closure(ticket_id: int, pending_refunds: int) -> None:
    if pending_refunds:
        raise BusinessRuleError(
            f"Ticket {ticket_id} has {pending_refunds} unresolved refund(s); approve or reject them before closing it"
        )
