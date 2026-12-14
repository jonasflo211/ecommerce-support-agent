"""API Pydantic schemas: input (Create/Update) and output (Out)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.db.models import (
    OrderStatus,
    RefundStatus,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)

# Money: Decimal with 2 decimal places, never float. In JSON it is a string ("129900.00").
Amount = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- customers


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=30)
    city: str | None = Field(default=None, max_length=80)


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)
    city: str | None = Field(default=None, max_length=80)


class CustomerOut(_Out):
    id: int
    name: str
    email: str
    phone: str | None
    city: str | None
    created_at: datetime


# ---------------------------------------------------------------- products


class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=60)
    price: Amount = Field(ge=0)
    stock: int = Field(default=0, ge=0)


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    price: Amount | None = Field(default=None, ge=0)
    stock: int | None = Field(default=None, ge=0)
    active: bool | None = None


class ProductOut(_Out):
    id: int
    sku: str
    name: str
    category: str
    price: Decimal
    stock: int
    active: bool


# ---------------------------------------------------------------- orders


class OrderItemCreate(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)


class OrderCreate(BaseModel):
    customer_id: int
    shipping_address: str = Field(min_length=1, max_length=250)
    items: list[OrderItemCreate] = Field(min_length=1)


class OrderUpdate(BaseModel):
    status: OrderStatus | None = None
    shipping_address: str | None = Field(default=None, min_length=1, max_length=250)
    carrier: str | None = Field(default=None, max_length=60)
    tracking_number: str | None = Field(default=None, max_length=60)


class OrderItemOut(_Out):
    id: int
    product_id: int
    quantity: int
    unit_price: Decimal
    subtotal: Decimal


class OrderOut(_Out):
    id: int
    customer_id: int
    status: OrderStatus
    total: Decimal
    shipping_address: str
    carrier: str | None
    tracking_number: str | None
    created_at: datetime
    shipped_at: datetime | None
    delivered_at: datetime | None


class OrderDetailOut(OrderOut):
    items: list[OrderItemOut]


# ---------------------------------------------------------------- tickets


class TicketCreate(BaseModel):
    customer_id: int
    order_id: int | None = None
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)
    category: TicketCategory
    priority: TicketPriority = TicketPriority.MEDIUM


class TicketUpdate(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: TicketCategory | None = None
    assigned_to: str | None = Field(default=None, max_length=120)


class CommentCreate(BaseModel):
    author: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1)


class CommentOut(_Out):
    id: int
    ticket_id: int
    author: str
    content: str
    created_at: datetime


class TicketOut(_Out):
    id: int
    customer_id: int
    order_id: int | None
    subject: str
    description: str
    category: TicketCategory
    status: TicketStatus
    priority: TicketPriority
    assigned_to: str | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class TicketDetailOut(TicketOut):
    comments: list[CommentOut]


# ---------------------------------------------------------------- refunds


class RefundCreate(BaseModel):
    order_id: int
    ticket_id: int | None = None
    amount: Amount = Field(gt=0)
    reason: str = Field(min_length=1)


class RefundOut(_Out):
    id: int
    order_id: int
    ticket_id: int | None
    amount: Decimal
    reason: str
    status: RefundStatus
    created_at: datetime


# ---------------------------------------------------------------- audit


class ActionLogOut(_Out):
    id: int
    action: str
    ticket_id: int | None
    order_id: int | None
    parameters: dict[str, Any]
    result: str | None
    success: bool
    required_confirmation: bool
    original_instruction: str | None
    created_at: datetime
