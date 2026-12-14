from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import EstadoReembolso, Pedido, Reembolso, Ticket
from app.schemas import ReembolsoCrear
from app.services import Conflicto, ErrorServicio
from app.services.comun import obtener_o_404
from app.services.reglas import validar_reembolsable


def listar(db: Session, *, pedido_id: int | None = None, estado: EstadoReembolso | None = None,
           limite: int = 50, offset: int = 0) -> Sequence[Reembolso]:
    q = select(Reembolso).order_by(Reembolso.id).limit(limite).offset(offset)
    if pedido_id is not None:
        q = q.where(Reembolso.pedido_id == pedido_id)
    if estado is not None:
        q = q.where(Reembolso.estado == estado)
    return db.scalars(q).all()


def obtener(db: Session, reembolso_id: int) -> Reembolso:
    return obtener_o_404(db, Reembolso, reembolso_id, "Reembolso")


def pendientes_de_ticket(db: Session, ticket_id: int) -> int:
    return db.scalar(
        select(func.count()).where(Reembolso.ticket_id == ticket_id, Reembolso.estado == EstadoReembolso.SOLICITADO)
    ) or 0


def comprometido(db: Session, pedido_id: int) -> Decimal:
    """Suma de reembolsos no rechazados del pedido (solicitados + aprobados)."""
    suma = db.scalar(
        select(func.coalesce(func.sum(Reembolso.monto), 0)).where(
            Reembolso.pedido_id == pedido_id, Reembolso.estado != EstadoReembolso.RECHAZADO
        )
    )
    return Decimal(suma)


def crear(db: Session, datos: ReembolsoCrear, hoy: datetime | None = None) -> Reembolso:
    pedido = obtener_o_404(db, Pedido, datos.pedido_id, "Pedido")
    validar_reembolsable(pedido, hoy)
    if datos.ticket_id is not None:
        ticket = obtener_o_404(db, Ticket, datos.ticket_id, "Ticket")
        if ticket.pedido_id != pedido.id:
            raise ErrorServicio(f"El ticket {ticket.id} no está asociado al pedido {pedido.id}")
    # Integridad mínima: nunca devolver más de lo que se pagó.
    disponible = pedido.total - comprometido(db, pedido.id)
    if datos.monto > disponible:
        raise Conflicto(f"El monto {datos.monto} supera lo disponible para reembolsar ({disponible})")
    reembolso = Reembolso(**datos.model_dump())
    db.add(reembolso)
    db.commit()
    return reembolso


def _resolver(db: Session, reembolso_id: int, estado: EstadoReembolso) -> Reembolso:
    reembolso = obtener(db, reembolso_id)
    if reembolso.estado != EstadoReembolso.SOLICITADO:
        raise Conflicto(f"El reembolso {reembolso_id} ya está {reembolso.estado}")
    reembolso.estado = estado
    db.commit()
    return reembolso


def aprobar(db: Session, reembolso_id: int) -> Reembolso:
    return _resolver(db, reembolso_id, EstadoReembolso.APROBADO)


def rechazar(db: Session, reembolso_id: int) -> Reembolso:
    return _resolver(db, reembolso_id, EstadoReembolso.RECHAZADO)
