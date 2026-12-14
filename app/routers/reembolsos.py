from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import EstadoReembolso, Reembolso
from app.routers.deps import DB, Limite, Offset
from app.schemas import ReembolsoCrear, ReembolsoOut
from app.services import reembolsos

router = APIRouter(prefix="/reembolsos", tags=["reembolsos"])


@router.get("", response_model=list[ReembolsoOut])
def listar(db: DB, pedido_id: int | None = None, estado: EstadoReembolso | None = None,
           limite: Limite = 50, offset: Offset = 0) -> Sequence[Reembolso]:
    return reembolsos.listar(db, pedido_id=pedido_id, estado=estado, limite=limite, offset=offset)


@router.get("/{reembolso_id}", response_model=ReembolsoOut)
def obtener(db: DB, reembolso_id: int) -> Reembolso:
    return reembolsos.obtener(db, reembolso_id)


@router.post("", response_model=ReembolsoOut, status_code=status.HTTP_201_CREATED)
def solicitar(db: DB, datos: ReembolsoCrear) -> Reembolso:
    return reembolsos.crear(db, datos)


@router.post("/{reembolso_id}/aprobar", response_model=ReembolsoOut)
def aprobar(db: DB, reembolso_id: int) -> Reembolso:
    return reembolsos.aprobar(db, reembolso_id)


@router.post("/{reembolso_id}/rechazar", response_model=ReembolsoOut)
def rechazar(db: DB, reembolso_id: int) -> Reembolso:
    return reembolsos.rechazar(db, reembolso_id)
