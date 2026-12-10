from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def ahora() -> datetime:
    return datetime.now(UTC)


class EstadoTicket(StrEnum):
    ABIERTO = "abierto"
    EN_PROGRESO = "en_progreso"
    RESUELTO = "resuelto"
    CERRADO = "cerrado"


class PrioridadTicket(StrEnum):
    BAJA = "baja"
    MEDIA = "media"
    ALTA = "alta"
    CRITICA = "critica"


def _enum(tipo: type[StrEnum], nombre: str) -> Enum:
    # Guarda el valor ("abierto") en vez del nombre del miembro ("ABIERTO").
    return Enum(tipo, name=nombre, values_callable=lambda e: [m.value for m in e])


class Cliente(Base):
    __tablename__ = "clientes"

    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    empresa: Mapped[str | None] = mapped_column(String(120))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)

    tickets: Mapped[list["Ticket"]] = relationship(back_populates="cliente")

    def __repr__(self) -> str:
        return f"<Cliente {self.id} {self.email}>"


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    titulo: Mapped[str] = mapped_column(String(200))
    descripcion: Mapped[str] = mapped_column(Text)
    estado: Mapped[EstadoTicket] = mapped_column(
        _enum(EstadoTicket, "estado_ticket"), default=EstadoTicket.ABIERTO, index=True
    )
    prioridad: Mapped[PrioridadTicket] = mapped_column(
        _enum(PrioridadTicket, "prioridad_ticket"), default=PrioridadTicket.MEDIA, index=True
    )
    categoria: Mapped[str] = mapped_column(String(50), index=True)
    asignado_a: Mapped[str | None] = mapped_column(String(120))
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    cerrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cliente: Mapped[Cliente] = relationship(back_populates="tickets")
    comentarios: Mapped[list["Comentario"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="Comentario.creado_en"
    )

    def __repr__(self) -> str:
        return f"<Ticket {self.id} [{self.estado}] {self.titulo!r}>"


class Comentario(Base):
    __tablename__ = "comentarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    autor: Mapped[str] = mapped_column(String(120))
    contenido: Mapped[str] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)

    ticket: Mapped[Ticket] = relationship(back_populates="comentarios")


class AccionLog(Base):
    """Registro de auditoría: cada acción que ejecuta el agente queda aquí."""

    __tablename__ = "acciones_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    accion: Mapped[str] = mapped_column(String(50), index=True)  # nombre de la tool, p. ej. "cerrar_ticket"
    # Sin FK a propósito: el log debe sobrevivir aunque el ticket se borre.
    ticket_id: Mapped[int | None] = mapped_column(index=True)
    parametros: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    resultado: Mapped[str | None] = mapped_column(Text)
    exito: Mapped[bool] = mapped_column(default=True)
    requirio_confirmacion: Mapped[bool] = mapped_column(default=False)
    instruccion_original: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)
