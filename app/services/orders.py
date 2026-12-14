from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Customer, Order, OrderItem, OrderStatus, Product, now
from app.schemas import OrderCreate, OrderUpdate
from app.services import Conflict, ServiceError
from app.services.common import apply_changes, get_or_404
from app.services.rules import validate_order_transition


def find(db: Session, *, customer_id: int | None = None, status: OrderStatus | None = None,
         limit: int = 50, offset: int = 0) -> Sequence[Order]:
    q = select(Order).order_by(Order.id).limit(limit).offset(offset)
    if customer_id is not None:
        q = q.where(Order.customer_id == customer_id)
    if status is not None:
        q = q.where(Order.status == status)
    return db.scalars(q).all()


def get(db: Session, order_id: int) -> Order:
    return get_or_404(db, Order, order_id, "Order")


def create(db: Session, data: OrderCreate) -> Order:
    """Create the order, freezing each product's current price and taking it out of stock."""
    get_or_404(db, Customer, data.customer_id, "Customer")
    order = Order(customer_id=data.customer_id, shipping_address=data.shipping_address, total=Decimal("0"))

    total = Decimal("0")
    for item in data.items:
        product = get_or_404(db, Product, item.product_id, "Product")
        if not product.active:
            raise ServiceError(f"Product {product.sku} is not active")
        if product.stock < item.quantity:
            raise Conflict(f"Not enough stock of {product.sku}: {product.stock} available, {item.quantity} requested")
        product.stock -= item.quantity
        order.items.append(OrderItem(product_id=product.id, quantity=item.quantity, unit_price=product.price))
        total += product.price * item.quantity

    order.total = total
    db.add(order)
    db.commit()
    return order


def update(db: Session, order_id: int, data: OrderUpdate) -> Order:
    order = get(db, order_id)
    previous_status = order.status
    if data.status is not None:
        validate_order_transition(previous_status, data.status)
    apply_changes(order, data)
    if data.status == OrderStatus.SHIPPED and order.shipped_at is None:
        order.shipped_at = now()
    if data.status == OrderStatus.DELIVERED and order.delivered_at is None:
        order.delivered_at = now()
    if data.status == OrderStatus.CANCELLED and previous_status != OrderStatus.CANCELLED:
        _return_stock(order)
    db.commit()
    return order


def cancel(db: Session, order_id: int) -> Order:
    """Cancel an order that has not shipped yet and return its items to stock."""
    return update(db, order_id, OrderUpdate(status=OrderStatus.CANCELLED))


def _return_stock(order: Order) -> None:
    for item in order.items:
        item.product.stock += item.quantity
