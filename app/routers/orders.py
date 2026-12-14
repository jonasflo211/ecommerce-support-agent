from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Order, OrderStatus
from app.routers.deps import DB, Limit, Offset
from app.schemas import OrderCreate, OrderDetailOut, OrderOut, OrderUpdate
from app.services import orders

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("", response_model=list[OrderOut])
def find(db: DB, customer_id: int | None = None, status: OrderStatus | None = None,
         limit: Limit = 50, offset: Offset = 0) -> Sequence[Order]:
    return orders.find(db, customer_id=customer_id, status=status, limit=limit, offset=offset)


@router.get("/{order_id}", response_model=OrderDetailOut)
def get(db: DB, order_id: int) -> Order:
    return orders.get(db, order_id)


@router.post("", response_model=OrderDetailOut, status_code=status.HTTP_201_CREATED)
def create(db: DB, data: OrderCreate) -> Order:
    return orders.create(db, data)


@router.patch("/{order_id}", response_model=OrderOut)
def update(db: DB, order_id: int, data: OrderUpdate) -> Order:
    return orders.update(db, order_id, data)
