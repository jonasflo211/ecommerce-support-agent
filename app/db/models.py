from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Enum, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

Dinero = Numeric(12, 2)


def ahora() -> datetime:
    return datetime.now(UTC)


def _enum(tipo: type[StrEnum], nombre: str) -> Enum:
    # Guarda el valor ("abierto") en vez del nombre del miembro ("ABIERTO").
    return Enum(tipo, name=nombre, values_callable=lambda e: [m.value for m in e])


# ---------------------------------------------------------------- enums


class EstadoPedido(StrEnum):
    PENDIENTE_PAGO = "pendiente_pago"
    PAGADO = "pagado"
    ENVIADO = "enviado"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"
    DEVUELTO = "devuelto"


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


class CategoriaTicket(StrEnum):
    ENVIO = "envio"
    DEVOLUCION = "devolucion"
    REEMBOLSO = "reembolso"
    PAGO = "pago"
    PRODUCTO_DEFECTUOSO = "producto_defectuoso"
    CUENTA = "cuenta"
    OTRO = "otro"


class EstadoReembolso(StrEnum):
    SOLICITADO = "solicitado"
    APROBADO = "aprobado"
    RECHAZADO = "rechazado"


# ---------------------------------------------------------------- catálogo y clientes


class Cliente(Base):
    __tablename__ = "clientes"

    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    telefono: Mapped[str | None] = mapped_column(String(30))
    ciudad: Mapped[str | None] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)

    pedidos: Mapped[list["Pedido"]] = relationship(back_populates="cliente")
    tickets: Mapped[list["Ticket"]] = relationship(back_populates="cliente")

    def __repr__(self) -> str:
        return f"<Cliente {self.id} {self.email}>"


class Producto(Base):
    __tablename__ = "productos"
    __table_args__ = (
        CheckConstraint("precio >= 0", name="ck_producto_precio_no_negativo"),
        CheckConstraint("stock >= 0", name="ck_producto_stock_no_negativo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    nombre: Mapped[str] = mapped_column(String(200))
    categoria: Mapped[str] = mapped_column(String(60), index=True)
    precio: Mapped[Decimal] = mapped_column(Dinero)
    stock: Mapped[int] = mapped_column(default=0)
    activo: Mapped[bool] = mapped_column(default=True)

    def __repr__(self) -> str:
        return f"<Producto {self.sku} {self.nombre!r}>"


# ---------------------------------------------------------------- pedidos


class Pedido(Base):
    __tablename__ = "pedidos"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    estado: Mapped[EstadoPedido] = mapped_column(
        _enum(EstadoPedido, "estado_pedido"), default=EstadoPedido.PENDIENTE_PAGO, index=True
    )
    total: Mapped[Decimal] = mapped_column(Dinero)
    direccion_envio: Mapped[str] = mapped_column(String(250))
    transportadora: Mapped[str | None] = mapped_column(String(60))
    numero_guia: Mapped[str | None] = mapped_column(String(60))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)
    enviado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entregado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cliente: Mapped[Cliente] = relationship(back_populates="pedidos")
    items: Mapped[list["ItemPedido"]] = relationship(back_populates="pedido", cascade="all, delete-orphan")
    tickets: Mapped[list["Ticket"]] = relationship(back_populates="pedido")
    reembolsos: Mapped[list["Reembolso"]] = relationship(back_populates="pedido")

    def __repr__(self) -> str:
        return f"<Pedido {self.id} [{self.estado}] {self.total}>"


class ItemPedido(Base):
    __tablename__ = "items_pedido"
    __table_args__ = (CheckConstraint("cantidad > 0", name="ck_item_cantidad_positiva"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(ForeignKey("pedidos.id", ondelete="CASCADE"), index=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id"))
    cantidad: Mapped[int]
    # Precio congelado al momento de la compra: el del catálogo puede cambiar después.
    precio_unitario: Mapped[Decimal] = mapped_column(Dinero)

    pedido: Mapped[Pedido] = relationship(back_populates="items")
    producto: Mapped[Producto] = relationship()

    @property
    def subtotal(self) -> Decimal:
        return self.precio_unitario * self.cantidad


# ---------------------------------------------------------------- soporte


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    pedido_id: Mapped[int | None] = mapped_column(ForeignKey("pedidos.id"), index=True)
    asunto: Mapped[str] = mapped_column(String(200))
    descripcion: Mapped[str] = mapped_column(Text)
    categoria: Mapped[CategoriaTicket] = mapped_column(_enum(CategoriaTicket, "categoria_ticket"), index=True)
    estado: Mapped[EstadoTicket] = mapped_column(
        _enum(EstadoTicket, "estado_ticket"), default=EstadoTicket.ABIERTO, index=True
    )
    prioridad: Mapped[PrioridadTicket] = mapped_column(
        _enum(PrioridadTicket, "prioridad_ticket"), default=PrioridadTicket.MEDIA, index=True
    )
    asignado_a: Mapped[str | None] = mapped_column(String(120))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    cerrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cliente: Mapped[Cliente] = relationship(back_populates="tickets")
    pedido: Mapped[Pedido | None] = relationship(back_populates="tickets")
    comentarios: Mapped[list["Comentario"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="Comentario.creado_en"
    )

    def __repr__(self) -> str:
        return f"<Ticket {self.id} [{self.estado}] {self.asunto!r}>"


class Comentario(Base):
    __tablename__ = "comentarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    autor: Mapped[str] = mapped_column(String(120))
    contenido: Mapped[str] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)

    ticket: Mapped[Ticket] = relationship(back_populates="comentarios")


class Reembolso(Base):
    __tablename__ = "reembolsos"
    __table_args__ = (CheckConstraint("monto > 0", name="ck_reembolso_monto_positivo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(ForeignKey("pedidos.id"), index=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"), index=True)
    monto: Mapped[Decimal] = mapped_column(Dinero)
    motivo: Mapped[str] = mapped_column(Text)
    estado: Mapped[EstadoReembolso] = mapped_column(
        _enum(EstadoReembolso, "estado_reembolso"), default=EstadoReembolso.SOLICITADO
    )
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)

    pedido: Mapped[Pedido] = relationship(back_populates="reembolsos")


class AccionLog(Base):
    """Registro de auditoría: cada acción que ejecuta el agente queda aquí."""

    __tablename__ = "acciones_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    accion: Mapped[str] = mapped_column(String(50), index=True)  # nombre de la tool, p. ej. "cerrar_ticket"
    # Sin FK a propósito: el log debe sobrevivir aunque el ticket o pedido se borre.
    ticket_id: Mapped[int | None] = mapped_column(index=True)
    pedido_id: Mapped[int | None] = mapped_column(index=True)
    parametros: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    resultado: Mapped[str | None] = mapped_column(Text)
    exito: Mapped[bool] = mapped_column(default=True)
    requirio_confirmacion: Mapped[bool] = mapped_column(default=False)
    instruccion_original: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)
