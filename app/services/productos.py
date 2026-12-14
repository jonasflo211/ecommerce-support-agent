from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Producto
from app.schemas import ProductoActualizar, ProductoCrear
from app.services import Conflicto
from app.services.comun import aplicar_cambios, obtener_o_404


def listar(db: Session, *, categoria: str | None = None, activo: bool | None = None,
           buscar: str | None = None, limite: int = 50, offset: int = 0) -> Sequence[Producto]:
    q = select(Producto).order_by(Producto.id).limit(limite).offset(offset)
    if categoria:
        q = q.where(Producto.categoria == categoria)
    if activo is not None:
        q = q.where(Producto.activo == activo)
    if buscar:
        q = q.where(Producto.nombre.ilike(f"%{buscar}%"))
    return db.scalars(q).all()


def obtener(db: Session, producto_id: int) -> Producto:
    return obtener_o_404(db, Producto, producto_id, "Producto")


def crear(db: Session, datos: ProductoCrear) -> Producto:
    if db.scalar(select(Producto).where(Producto.sku == datos.sku)) is not None:
        raise Conflicto(f"Ya existe un producto con SKU {datos.sku}")
    producto = Producto(**datos.model_dump())
    db.add(producto)
    db.commit()
    return producto


def actualizar(db: Session, producto_id: int, datos: ProductoActualizar) -> Producto:
    producto = obtener(db, producto_id)
    aplicar_cambios(producto, datos)
    db.commit()
    return producto


def desactivar(db: Session, producto_id: int) -> Producto:
    """Baja lógica: los pedidos viejos siguen apuntando al producto."""
    producto = obtener(db, producto_id)
    producto.activo = False
    db.commit()
    return producto
