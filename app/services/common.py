from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import Base
from app.services import NotFound

M = TypeVar("M", bound=Base)


def get_or_404(db: Session, model: type[M], id_: int, label: str) -> M:
    obj = db.get(model, id_)
    if obj is None:
        raise NotFound(f"{label} {id_} does not exist")
    return obj


def apply_changes(obj: Any, data: BaseModel) -> None:
    """Copy onto the object only the fields sent in the request (partial PATCH)."""
    for field_name, value in data.model_dump(exclude_unset=True).items():
        setattr(obj, field_name, value)
