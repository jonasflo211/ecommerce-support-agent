from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Customer
from app.routers.deps import DB, Limit, Offset
from app.schemas import CustomerCreate, CustomerOut, CustomerUpdate
from app.services import customers

router = APIRouter(prefix="/customers", tags=["customers"])


@router.get("", response_model=list[CustomerOut])
def find(db: DB, email: str | None = None, city: str | None = None, name: str | None = None,
         limit: Limit = 50, offset: Offset = 0) -> Sequence[Customer]:
    return customers.find(db, email=email, city=city, name=name, limit=limit, offset=offset)


@router.get("/{customer_id}", response_model=CustomerOut)
def get(db: DB, customer_id: int) -> Customer:
    return customers.get(db, customer_id)


@router.post("", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
def create(db: DB, data: CustomerCreate) -> Customer:
    return customers.create(db, data)


@router.patch("/{customer_id}", response_model=CustomerOut)
def update(db: DB, customer_id: int, data: CustomerUpdate) -> Customer:
    return customers.update(db, customer_id, data)
