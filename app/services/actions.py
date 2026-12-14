from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ActionLog


def find(db: Session, *, action: str | None = None, ticket_id: int | None = None, order_id: int | None = None,
         success: bool | None = None, limit: int = 50, offset: int = 0) -> Sequence[ActionLog]:
    """The agent's audit log, from the most recent action to the oldest."""
    q = select(ActionLog).order_by(ActionLog.id.desc()).limit(limit).offset(offset)
    if action:
        q = q.where(ActionLog.action == action)
    if ticket_id is not None:
        q = q.where(ActionLog.ticket_id == ticket_id)
    if order_id is not None:
        q = q.where(ActionLog.order_id == order_id)
    if success is not None:
        q = q.where(ActionLog.success == success)
    return db.scalars(q).all()
