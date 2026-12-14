from collections.abc import Sequence

from fastapi import APIRouter

from app.db.models import AccionLog
from app.routers.deps import DB, Limite, Offset
from app.schemas import AccionLogOut
from app.services import acciones

router = APIRouter(prefix="/acciones", tags=["auditoría"])


@router.get("", response_model=list[AccionLogOut])
def listar(db: DB, accion: str | None = None, ticket_id: int | None = None, pedido_id: int | None = None,
           exito: bool | None = None, limite: Limite = 50, offset: Offset = 0) -> Sequence[AccionLog]:
    """Log de auditoría: cada acción del agente, con su instrucción original. Solo lectura."""
    return acciones.listar(db, accion=accion, ticket_id=ticket_id, pedido_id=pedido_id, exito=exito,
                           limite=limite, offset=offset)
