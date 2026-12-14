from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import Base
from app.services import NoEncontrado

M = TypeVar("M", bound=Base)


def obtener_o_404(db: Session, modelo: type[M], id_: int, nombre: str) -> M:
    obj = db.get(modelo, id_)
    if obj is None:
        raise NoEncontrado(f"{nombre} {id_} no existe")
    return obj


def aplicar_cambios(obj: Any, datos: BaseModel) -> None:
    """Copia al objeto solo los campos que vinieron en el request (PATCH parcial)."""
    for campo, valor in datos.model_dump(exclude_unset=True).items():
        setattr(obj, campo, valor)
