from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Order, Refund, RefundStatus, Ticket
from app.schemas import RefundCreate
from app.services import Conflict, ServiceError
from app.services.common import get_or_404
from app.services.rules import validate_refundable


def find(db: Session, *, order_id: int | None = None, status: RefundStatus | None = None,
         limit: int = 50, offset: int = 0) -> Sequence[Refund]:
    q = select(Refund).order_by(Refund.id).limit(limit).offset(offset)
    if order_id is not None:
        q = q.where(Refund.order_id == order_id)
    if status is not None:
        q = q.where(Refund.status == status)
    return db.scalars(q).all()


def get(db: Session, refund_id: int) -> Refund:
    return get_or_404(db, Refund, refund_id, "Refund")


def pending_for_ticket(db: Session, ticket_id: int) -> int:
    return db.scalar(
        select(func.count()).where(Refund.ticket_id == ticket_id, Refund.status == RefundStatus.REQUESTED)
    ) or 0


def committed(db: Session, order_id: int) -> Decimal:
    """Sum of the order's refunds that were not rejected (requested + approved)."""
    total = db.scalar(
        select(func.coalesce(func.sum(Refund.amount), 0)).where(
            Refund.order_id == order_id, Refund.status != RefundStatus.REJECTED
        )
    )
    return Decimal(total)


def create(db: Session, data: RefundCreate, today: datetime | None = None) -> Refund:
    order = get_or_404(db, Order, data.order_id, "Order")
    validate_refundable(order, today)
    if data.ticket_id is not None:
        ticket = get_or_404(db, Ticket, data.ticket_id, "Ticket")
        if ticket.order_id != order.id:
            raise ServiceError(f"Ticket {ticket.id} is not linked to order {order.id}")
    # Basic integrity: never refund more than what was paid.
    available = order.total - committed(db, order.id)
    if data.amount > available:
        raise Conflict(f"The amount {data.amount} exceeds what is available to refund ({available})")
    refund = Refund(**data.model_dump())
    db.add(refund)
    db.commit()
    return refund


def _resolve(db: Session, refund_id: int, status: RefundStatus) -> Refund:
    refund = get(db, refund_id)
    if refund.status != RefundStatus.REQUESTED:
        raise Conflict(f"Refund {refund_id} is already {refund.status}")
    refund.status = status
    db.commit()
    return refund


def approve(db: Session, refund_id: int) -> Refund:
    return _resolve(db, refund_id, RefundStatus.APPROVED)


def reject(db: Session, refund_id: int) -> Refund:
    return _resolve(db, refund_id, RefundStatus.REJECTED)
