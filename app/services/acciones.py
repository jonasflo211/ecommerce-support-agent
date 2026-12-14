from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AccionLog


def listar(db: Session, *, accion: str | None = None, ticket_id: int | None = None, pedido_id: int | None = None,
           exito: bool | None = None, limite: int = 50, offset: int = 0) -> Sequence[AccionLog]:
    """Log de auditoría del agente, de la acción más reciente a la más antigua."""
    q = select(AccionLog).order_by(AccionLog.id.desc()).limit(limite).offset(offset)
    if accion:
        q = q.where(AccionLog.accion == accion)
    if ticket_id is not None:
        q = q.where(AccionLog.ticket_id == ticket_id)
    if pedido_id is not None:
        q = q.where(AccionLog.pedido_id == pedido_id)
    if exito is not None:
        q = q.where(AccionLog.exito == exito)
    return db.scalars(q).all()
