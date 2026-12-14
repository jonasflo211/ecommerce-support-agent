from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Comment,
    Customer,
    Order,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    now,
)
from app.schemas import CommentCreate, TicketCreate, TicketUpdate
from app.services import ServiceError, refunds
from app.services.common import apply_changes, get_or_404
from app.services.rules import validate_ticket_closure


def find(db: Session, *, customer_id: int | None = None, order_id: int | None = None,
         status: TicketStatus | None = None, priority: TicketPriority | None = None,
         category: TicketCategory | None = None, limit: int = 50, offset: int = 0) -> Sequence[Ticket]:
    q = select(Ticket).order_by(Ticket.id).limit(limit).offset(offset)
    if customer_id is not None:
        q = q.where(Ticket.customer_id == customer_id)
    if order_id is not None:
        q = q.where(Ticket.order_id == order_id)
    if status is not None:
        q = q.where(Ticket.status == status)
    if priority is not None:
        q = q.where(Ticket.priority == priority)
    if category is not None:
        q = q.where(Ticket.category == category)
    return db.scalars(q).all()


def get(db: Session, ticket_id: int) -> Ticket:
    return get_or_404(db, Ticket, ticket_id, "Ticket")


def create(db: Session, data: TicketCreate) -> Ticket:
    get_or_404(db, Customer, data.customer_id, "Customer")
    if data.order_id is not None:
        order = get_or_404(db, Order, data.order_id, "Order")
        if order.customer_id != data.customer_id:
            raise ServiceError(f"Order {order.id} does not belong to customer {data.customer_id}")
    ticket = Ticket(**data.model_dump())
    db.add(ticket)
    db.commit()
    return ticket


def update(db: Session, ticket_id: int, data: TicketUpdate) -> Ticket:
    ticket = get(db, ticket_id)
    if data.status == TicketStatus.CLOSED:
        validate_ticket_closure(ticket.id, refunds.pending_for_ticket(db, ticket.id))
    apply_changes(ticket, data)
    # closed_at always matches the status: set when closing, cleared when reopening.
    if data.status == TicketStatus.CLOSED and ticket.closed_at is None:
        ticket.closed_at = now()
    elif data.status is not None and data.status != TicketStatus.CLOSED:
        ticket.closed_at = None
    db.commit()
    return ticket


def add_comment(db: Session, ticket_id: int, data: CommentCreate) -> Comment:
    ticket = get(db, ticket_id)
    comment = Comment(ticket_id=ticket.id, **data.model_dump())
    db.add(comment)
    db.commit()
    return comment
