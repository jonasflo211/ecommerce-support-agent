from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import CategoriaTicket, Comentario, EstadoTicket, PrioridadTicket, Ticket
from app.routers.deps import DB, Limite, Offset
from app.schemas import (
    ComentarioCrear,
    ComentarioOut,
    TicketActualizar,
    TicketCrear,
    TicketDetalleOut,
    TicketOut,
)
from app.services import tickets

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("", response_model=list[TicketOut])
def listar(db: DB, cliente_id: int | None = None, pedido_id: int | None = None,
           estado: EstadoTicket | None = None, prioridad: PrioridadTicket | None = None,
           categoria: CategoriaTicket | None = None,
           limite: Limite = 50, offset: Offset = 0) -> Sequence[Ticket]:
    return tickets.listar(db, cliente_id=cliente_id, pedido_id=pedido_id, estado=estado,
                          prioridad=prioridad, categoria=categoria, limite=limite, offset=offset)


@router.get("/{ticket_id}", response_model=TicketDetalleOut)
def obtener(db: DB, ticket_id: int) -> Ticket:
    return tickets.obtener(db, ticket_id)


@router.post("", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
def crear(db: DB, datos: TicketCrear) -> Ticket:
    return tickets.crear(db, datos)


@router.patch("/{ticket_id}", response_model=TicketOut)
def actualizar(db: DB, ticket_id: int, datos: TicketActualizar) -> Ticket:
    return tickets.actualizar(db, ticket_id, datos)


@router.post("/{ticket_id}/comentarios", response_model=ComentarioOut, status_code=status.HTTP_201_CREATED)
def comentar(db: DB, ticket_id: int, datos: ComentarioCrear) -> Comentario:
    return tickets.comentar(db, ticket_id, datos)
