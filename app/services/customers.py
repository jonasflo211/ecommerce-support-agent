from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Customer
from app.schemas import CustomerCreate, CustomerUpdate
from app.services import Conflict
from app.services.common import apply_changes, get_or_404


def _email_available(db: Session, email: str, except_id: int | None = None) -> None:
    existing = db.scalar(select(Customer).where(Customer.email == email))
    if existing is not None and existing.id != except_id:
        raise Conflict(f"A customer with email {email} already exists")


def find(db: Session, *, email: str | None = None, city: str | None = None, name: str | None = None,
         limit: int = 50, offset: int = 0) -> Sequence[Customer]:
    q = select(Customer).order_by(Customer.id).limit(limit).offset(offset)
    if email:
        q = q.where(Customer.email == email)
    if city:
        q = q.where(Customer.city == city)
    if name:
        q = q.where(Customer.name.ilike(f"%{name}%"))
    return db.scalars(q).all()


def get(db: Session, customer_id: int) -> Customer:
    return get_or_404(db, Customer, customer_id, "Customer")


def create(db: Session, data: CustomerCreate) -> Customer:
    _email_available(db, data.email)
    customer = Customer(**data.model_dump())
    db.add(customer)
    db.commit()
    return customer


def update(db: Session, customer_id: int, data: CustomerUpdate) -> Customer:
    customer = get(db, customer_id)
    if data.email is not None:
        _email_available(db, data.email, except_id=customer_id)
    apply_changes(customer, data)
    db.commit()
    return customer
