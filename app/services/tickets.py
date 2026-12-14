from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    CategoriaTicket,
    Cliente,
    Comentario,
    EstadoTicket,
    Pedido,
    PrioridadTicket,
    Ticket,
    ahora,
)
from app.schemas import ComentarioCrear, TicketActualizar, TicketCrear
from app.services import ErrorServicio, reembolsos
from app.services.comun import aplicar_cambios, obtener_o_404
from app.services.reglas import validar_cierre_ticket


def listar(db: Session, *, cliente_id: int | None = None, pedido_id: int | None = None,
           estado: EstadoTicket | None = None, prioridad: PrioridadTicket | None = None,
           categoria: CategoriaTicket | None = None, limite: int = 50, offset: int = 0) -> Sequence[Ticket]:
    q = select(Ticket).order_by(Ticket.id).limit(limite).offset(offset)
    if cliente_id is not None:
        q = q.where(Ticket.cliente_id == cliente_id)
    if pedido_id is not None:
        q = q.where(Ticket.pedido_id == pedido_id)
    if estado is not None:
        q = q.where(Ticket.estado == estado)
    if prioridad is not None:
        q = q.where(Ticket.prioridad == prioridad)
    if categoria is not None:
        q = q.where(Ticket.categoria == categoria)
    return db.scalars(q).all()


def obtener(db: Session, ticket_id: int) -> Ticket:
    return obtener_o_404(db, Ticket, ticket_id, "Ticket")


def crear(db: Session, datos: TicketCrear) -> Ticket:
    obtener_o_404(db, Cliente, datos.cliente_id, "Cliente")
    if datos.pedido_id is not None:
        pedido = obtener_o_404(db, Pedido, datos.pedido_id, "Pedido")
        if pedido.cliente_id != datos.cliente_id:
            raise ErrorServicio(f"El pedido {pedido.id} no pertenece al cliente {datos.cliente_id}")
    ticket = Ticket(**datos.model_dump())
    db.add(ticket)
    db.commit()
    return ticket


def actualizar(db: Session, ticket_id: int, datos: TicketActualizar) -> Ticket:
    ticket = obtener(db, ticket_id)
    if datos.estado == EstadoTicket.CERRADO:
        validar_cierre_ticket(ticket.id, reembolsos.pendientes_de_ticket(db, ticket.id))
    aplicar_cambios(ticket, datos)
    # cerrado_en refleja siempre el estado: se marca al cerrar y se limpia al reabrir.
    if datos.estado == EstadoTicket.CERRADO and ticket.cerrado_en is None:
        ticket.cerrado_en = ahora()
    elif datos.estado is not None and datos.estado != EstadoTicket.CERRADO:
        ticket.cerrado_en = None
    db.commit()
    return ticket


def comentar(db: Session, ticket_id: int, datos: ComentarioCrear) -> Comentario:
    ticket = obtener(db, ticket_id)
    comentario = Comentario(ticket_id=ticket.id, **datos.model_dump())
    db.add(comentario)
    db.commit()
    return comentario
