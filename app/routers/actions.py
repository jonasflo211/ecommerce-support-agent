from collections.abc import Sequence

from fastapi import APIRouter

from app.db.models import ActionLog
from app.routers.deps import DB, Limit, Offset
from app.schemas import ActionLogOut
from app.services import actions

router = APIRouter(prefix="/actions", tags=["audit"])


@router.get("", response_model=list[ActionLogOut])
def find(db: DB, action: str | None = None, ticket_id: int | None = None, order_id: int | None = None,
         success: bool | None = None, limit: Limit = 50, offset: Offset = 0) -> Sequence[ActionLog]:
    """Audit log: every agent action with its original instruction. Read-only."""
    return actions.find(db, action=action, ticket_id=ticket_id, order_id=order_id, success=success,
                        limit=limit, offset=offset)
