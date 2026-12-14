"""Schemas Pydantic de la API: entrada (Crear/Actualizar) y salida (Out)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.db.models import (
    CategoriaTicket,
    EstadoPedido,
    EstadoReembolso,
    EstadoTicket,
    PrioridadTicket,
)

# Dinero: Decimal con 2 decimales, nunca float. En JSON sale como string ("129900.00").
Monto = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- clientes


class ClienteCrear(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    email: EmailStr
    telefono: str | None = Field(default=None, max_length=30)
    ciudad: str | None = Field(default=None, max_length=80)


class ClienteActualizar(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    telefono: str | None = Field(default=None, max_length=30)
    ciudad: str | None = Field(default=None, max_length=80)


class ClienteOut(_Out):
    id: int
    nombre: str
    email: str
    telefono: str | None
    ciudad: str | None
    creado_en: datetime


# ---------------------------------------------------------------- productos


class ProductoCrear(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    nombre: str = Field(min_length=1, max_length=200)
    categoria: str = Field(min_length=1, max_length=60)
    precio: Monto = Field(ge=0)
    stock: int = Field(default=0, ge=0)


class ProductoActualizar(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=200)
    categoria: str | None = Field(default=None, min_length=1, max_length=60)
    precio: Monto | None = Field(default=None, ge=0)
    stock: int | None = Field(default=None, ge=0)
    activo: bool | None = None


class ProductoOut(_Out):
    id: int
    sku: str
    nombre: str
    categoria: str
    precio: Decimal
    stock: int
    activo: bool


# ---------------------------------------------------------------- pedidos


class ItemCrear(BaseModel):
    producto_id: int
    cantidad: int = Field(gt=0)


class PedidoCrear(BaseModel):
    cliente_id: int
    direccion_envio: str = Field(min_length=1, max_length=250)
    items: list[ItemCrear] = Field(min_length=1)


class PedidoActualizar(BaseModel):
    estado: EstadoPedido | None = None
    direccion_envio: str | None = Field(default=None, min_length=1, max_length=250)
    transportadora: str | None = Field(default=None, max_length=60)
    numero_guia: str | None = Field(default=None, max_length=60)


class ItemOut(_Out):
    id: int
    producto_id: int
    cantidad: int
    precio_unitario: Decimal
    subtotal: Decimal


class PedidoOut(_Out):
    id: int
    cliente_id: int
    estado: EstadoPedido
    total: Decimal
    direccion_envio: str
    transportadora: str | None
    numero_guia: str | None
    creado_en: datetime
    enviado_en: datetime | None
    entregado_en: datetime | None


class PedidoDetalleOut(PedidoOut):
    items: list[ItemOut]


# ---------------------------------------------------------------- tickets


class TicketCrear(BaseModel):
    cliente_id: int
    pedido_id: int | None = None
    asunto: str = Field(min_length=1, max_length=200)
    descripcion: str = Field(min_length=1)
    categoria: CategoriaTicket
    prioridad: PrioridadTicket = PrioridadTicket.MEDIA


class TicketActualizar(BaseModel):
    asunto: str | None = Field(default=None, min_length=1, max_length=200)
    estado: EstadoTicket | None = None
    prioridad: PrioridadTicket | None = None
    categoria: CategoriaTicket | None = None
    asignado_a: str | None = Field(default=None, max_length=120)


class ComentarioCrear(BaseModel):
    autor: str = Field(min_length=1, max_length=120)
    contenido: str = Field(min_length=1)


class ComentarioOut(_Out):
    id: int
    ticket_id: int
    autor: str
    contenido: str
    creado_en: datetime


class TicketOut(_Out):
    id: int
    cliente_id: int
    pedido_id: int | None
    asunto: str
    descripcion: str
    categoria: CategoriaTicket
    estado: EstadoTicket
    prioridad: PrioridadTicket
    asignado_a: str | None
    creado_en: datetime
    actualizado_en: datetime
    cerrado_en: datetime | None


class TicketDetalleOut(TicketOut):
    comentarios: list[ComentarioOut]


# ---------------------------------------------------------------- reembolsos


class ReembolsoCrear(BaseModel):
    pedido_id: int
    ticket_id: int | None = None
    monto: Monto = Field(gt=0)
    motivo: str = Field(min_length=1)


class ReembolsoOut(_Out):
    id: int
    pedido_id: int
    ticket_id: int | None
    monto: Decimal
    motivo: str
    estado: EstadoReembolso
    creado_en: datetime


# ---------------------------------------------------------------- auditoría


class AccionLogOut(_Out):
    id: int
    accion: str
    ticket_id: int | None
    pedido_id: int | None
    parametros: dict[str, Any]
    resultado: str | None
    exito: bool
    requirio_confirmacion: bool
    instruccion_original: str | None
    creado_en: datetime
