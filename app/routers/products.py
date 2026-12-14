from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Product
from app.routers.deps import DB, Limit, Offset
from app.schemas import ProductCreate, ProductOut, ProductUpdate
from app.services import products

router = APIRouter(prefix="/products", tags=["products"])


@router.get("", response_model=list[ProductOut])
def find(db: DB, category: str | None = None, active: bool | None = None, search: str | None = None,
         limit: Limit = 50, offset: Offset = 0) -> Sequence[Product]:
    return products.find(db, category=category, active=active, search=search, limit=limit, offset=offset)


@router.get("/{product_id}", response_model=ProductOut)
def get(db: DB, product_id: int) -> Product:
    return products.get(db, product_id)


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create(db: DB, data: ProductCreate) -> Product:
    return products.create(db, data)


@router.patch("/{product_id}", response_model=ProductOut)
def update(db: DB, product_id: int, data: ProductUpdate) -> Product:
    return products.update(db, product_id, data)


@router.delete("/{product_id}", response_model=ProductOut)
def deactivate(db: DB, product_id: int) -> Product:
    """Soft delete: marks the product as inactive instead of deleting it."""
    return products.deactivate(db, product_id)
