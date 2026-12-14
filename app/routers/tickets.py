from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Comment, Ticket, TicketCategory, TicketPriority, TicketStatus
from app.routers.deps import DB, Limit, Offset
from app.schemas import (
    CommentCreate,
    CommentOut,
    TicketCreate,
    TicketDetailOut,
    TicketOut,
    TicketUpdate,
)
from app.services import tickets

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("", response_model=list[TicketOut])
def find(db: DB, customer_id: int | None = None, order_id: int | None = None,
         status: TicketStatus | None = None, priority: TicketPriority | None = None,
         category: TicketCategory | None = None,
         limit: Limit = 50, offset: Offset = 0) -> Sequence[Ticket]:
    return tickets.find(db, customer_id=customer_id, order_id=order_id, status=status,
                        priority=priority, category=category, limit=limit, offset=offset)


@router.get("/{ticket_id}", response_model=TicketDetailOut)
def get(db: DB, ticket_id: int) -> Ticket:
    return tickets.get(db, ticket_id)


@router.post("", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
def create(db: DB, data: TicketCreate) -> Ticket:
    return tickets.create(db, data)


@router.patch("/{ticket_id}", response_model=TicketOut)
def update(db: DB, ticket_id: int, data: TicketUpdate) -> Ticket:
    return tickets.update(db, ticket_id, data)


@router.post("/{ticket_id}/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
def add_comment(db: DB, ticket_id: int, data: CommentCreate) -> Comment:
    return tickets.add_comment(db, ticket_id, data)
