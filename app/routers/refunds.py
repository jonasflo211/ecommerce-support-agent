from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Refund, RefundStatus
from app.routers.deps import DB, Limit, Offset
from app.schemas import RefundCreate, RefundOut
from app.services import refunds

router = APIRouter(prefix="/refunds", tags=["refunds"])


@router.get("", response_model=list[RefundOut])
def find(db: DB, order_id: int | None = None, status: RefundStatus | None = None,
         limit: Limit = 50, offset: Offset = 0) -> Sequence[Refund]:
    return refunds.find(db, order_id=order_id, status=status, limit=limit, offset=offset)


@router.get("/{refund_id}", response_model=RefundOut)
def get(db: DB, refund_id: int) -> Refund:
    return refunds.get(db, refund_id)


@router.post("", response_model=RefundOut, status_code=status.HTTP_201_CREATED)
def request(db: DB, data: RefundCreate) -> Refund:
    return refunds.create(db, data)


@router.post("/{refund_id}/approve", response_model=RefundOut)
def approve(db: DB, refund_id: int) -> Refund:
    return refunds.approve(db, refund_id)


@router.post("/{refund_id}/reject", response_model=RefundOut)
def reject(db: DB, refund_id: int) -> Refund:
    return refunds.reject(db, refund_id)
