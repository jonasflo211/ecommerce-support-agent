from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Product
from app.schemas import ProductCreate, ProductUpdate
from app.services import Conflict
from app.services.common import apply_changes, get_or_404


def find(db: Session, *, category: str | None = None, active: bool | None = None,
         search: str | None = None, limit: int = 50, offset: int = 0) -> Sequence[Product]:
    q = select(Product).order_by(Product.id).limit(limit).offset(offset)
    if category:
        q = q.where(Product.category == category)
    if active is not None:
        q = q.where(Product.active == active)
    if search:
        q = q.where(Product.name.ilike(f"%{search}%"))
    return db.scalars(q).all()


def get(db: Session, product_id: int) -> Product:
    return get_or_404(db, Product, product_id, "Product")


def create(db: Session, data: ProductCreate) -> Product:
    if db.scalar(select(Product).where(Product.sku == data.sku)) is not None:
        raise Conflict(f"A product with SKU {data.sku} already exists")
    product = Product(**data.model_dump())
    db.add(product)
    db.commit()
    return product


def update(db: Session, product_id: int, data: ProductUpdate) -> Product:
    product = get(db, product_id)
    apply_changes(product, data)
    db.commit()
    return product


def deactivate(db: Session, product_id: int) -> Product:
    """Soft delete: old orders keep pointing to the product."""
    product = get(db, product_id)
    product.active = False
    db.commit()
    return product
