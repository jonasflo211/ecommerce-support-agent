from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Producto
from app.routers.deps import DB, Limite, Offset
from app.schemas import ProductoActualizar, ProductoCrear, ProductoOut
from app.services import productos

router = APIRouter(prefix="/productos", tags=["productos"])


@router.get("", response_model=list[ProductoOut])
def listar(db: DB, categoria: str | None = None, activo: bool | None = None, buscar: str | None = None,
           limite: Limite = 50, offset: Offset = 0) -> Sequence[Producto]:
    return productos.listar(db, categoria=categoria, activo=activo, buscar=buscar, limite=limite, offset=offset)


@router.get("/{producto_id}", response_model=ProductoOut)
def obtener(db: DB, producto_id: int) -> Producto:
    return productos.obtener(db, producto_id)


@router.post("", response_model=ProductoOut, status_code=status.HTTP_201_CREATED)
def crear(db: DB, datos: ProductoCrear) -> Producto:
    return productos.crear(db, datos)


@router.patch("/{producto_id}", response_model=ProductoOut)
def actualizar(db: DB, producto_id: int, datos: ProductoActualizar) -> Producto:
    return productos.actualizar(db, producto_id, datos)


@router.delete("/{producto_id}", response_model=ProductoOut)
def desactivar(db: DB, producto_id: int) -> Producto:
    """Baja lógica: marca el producto como inactivo, no lo borra."""
    return productos.desactivar(db, producto_id)
