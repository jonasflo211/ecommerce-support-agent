"""Populate the database with reproducible sample data for an online store.

The data (names, products, cities, ticket texts) is in Spanish on purpose: it is a Colombian store.

Usage:
    uv run python -m scripts.seed               # drop everything and seed again
    uv run python -m scripts.seed --if-empty    # only seed if the database is empty (deletes nothing)
"""

import random
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    Comment,
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Product,
    Refund,
    RefundStatus,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from app.db.session import engine as default_engine

# Fixed reference date so the seed doesn't depend on the day it runs.
BASE_DATE = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)

CUSTOMERS: list[tuple[str, str, str]] = [
    ("Laura Gómez", "laura.gomez@example.com", "Bogotá"),
    ("Carlos Ruiz", "carlos.ruiz@example.com", "Medellín"),
    ("María Fernanda López", "mf.lopez@example.com", "Cali"),
    ("Andrés Martínez", "andres.martinez@example.com", "Barranquilla"),
    ("Sofía Herrera", "sofia.herrera@example.com", "Bucaramanga"),
    ("Julián Castro", "julian.castro@example.com", "Bogotá"),
    ("Valentina Ríos", "valentina.rios@example.com", "Pereira"),
    ("Diego Torres", "diego.torres@example.com", "Cartagena"),
    ("Paula Restrepo", "paula.restrepo@example.com", "Medellín"),
    ("Santiago Mejía", "santiago.mejia@example.com", "Manizales"),
]

# (sku, name, category, price in COP)
PRODUCTS: list[tuple[str, str, str, int]] = [
    ("ELEC-001", "Audífonos inalámbricos con cancelación de ruido", "electronica", 389_900),
    ("ELEC-002", "Cargador rápido USB-C 65W", "electronica", 119_900),
    ("ELEC-003", "Smartwatch deportivo", "electronica", 549_900),
    ("ELEC-004", "Teclado mecánico inalámbrico", "electronica", 279_900),
    ("HOG-001", "Cafetera de goteo programable", "hogar", 229_900),
    ("HOG-002", "Juego de sábanas 400 hilos doble", "hogar", 189_900),
    ("HOG-003", "Lámpara de escritorio LED", "hogar", 99_900),
    ("ROP-001", "Chaqueta impermeable unisex", "ropa", 259_900),
    ("ROP-002", "Tenis para correr", "ropa", 349_900),
    ("ROP-003", "Camiseta de algodón orgánico", "ropa", 59_900),
    ("DEP-001", "Mat de yoga antideslizante", "deportes", 129_900),
    ("DEP-002", "Mancuernas ajustables 20 kg", "deportes", 459_900),
    ("LIB-001", "Libro: Clean Code (edición en español)", "libros", 149_900),
    ("LIB-002", "Agenda 2027 tapa dura", "libros", 45_900),
]

CARRIERS: list[str] = ["Servientrega", "Coordinadora", "Interrapidísimo", "Envía"]
HUMAN_AGENTS: list[str] = ["Ana Pérez", "Luis Moreno", "Camila Vargas"]

# Which tickets make sense for each order status: (category, subject, description).
ISSUES_BY_STATUS: dict[OrderStatus, list[tuple[TicketCategory, str, str]]] = {
    OrderStatus.PENDING_PAYMENT: [
        (TicketCategory.PAYMENT, "El pago con PSE no se confirma", "Pagué por PSE y el pedido sigue como pendiente de pago."),
        (TicketCategory.PAYMENT, "Tarjeta rechazada", "Mi tarjeta es rechazada al finalizar la compra aunque tiene cupo."),
    ],
    OrderStatus.PAID: [
        (TicketCategory.SHIPPING, "¿Cuándo despachan mi pedido?", "Pagué hace varios días y todavía no tengo número de guía."),
        (TicketCategory.OTHER, "Quiero cambiar la dirección de envío", "Me mudé y necesito que el pedido llegue a otra dirección."),
    ],
    OrderStatus.SHIPPED: [
        (TicketCategory.SHIPPING, "Mi pedido no avanza en la transportadora", "La guía lleva cuatro días sin movimiento."),
        (TicketCategory.SHIPPING, "La transportadora dice entregado pero no lo recibí", "El rastreo indica entregado y nadie recibió el paquete."),
    ],
    OrderStatus.DELIVERED: [
        (TicketCategory.DEFECTIVE_PRODUCT, "Producto llegó dañado", "La caja llegó golpeada y el producto no enciende."),
        (TicketCategory.RETURN, "Quiero devolver un producto", "La talla no me quedó, quiero hacer la devolución."),
        (TicketCategory.DEFECTIVE_PRODUCT, "Falta un artículo en el pedido", "Pedí dos productos y en la caja solo venía uno."),
    ],
    OrderStatus.CANCELLED: [
        (TicketCategory.REFUND, "No me han devuelto el dinero", "Cancelé el pedido hace una semana y el reembolso no aparece."),
    ],
    OrderStatus.RETURNED: [
        (TicketCategory.REFUND, "Estado de mi reembolso", "Ya devolví el producto, ¿cuándo me reembolsan?"),
    ],
}

ISSUES_WITHOUT_ORDER: list[tuple[TicketCategory, str, str]] = [
    (TicketCategory.ACCOUNT, "No puedo iniciar sesión", "Al ingresar aparece 'contraseña inválida' aunque la acabo de cambiar."),
    (TicketCategory.ACCOUNT, "Cambiar el correo de mi cuenta", "Quiero actualizar el correo asociado a mi cuenta."),
    (TicketCategory.OTHER, "¿Hacen envíos internacionales?", "Quisiera saber si envían a Ecuador."),
]

SUPPORT_COMMENTS: list[str] = [
    "Estamos revisando tu caso, te contamos en breve.",
    "¿Puedes enviarnos una foto del producto o del empaque?",
    "Escalamos el caso con la transportadora.",
    "Ya aplicamos la solución, por favor confirma.",
]
CUSTOMER_COMMENTS: list[str] = [
    "Adjunto la foto solicitada.",
    "Sigue igual, ¿alguna novedad?",
    "Perfecto, muchas gracias.",
    "Necesito una respuesta pronto por favor.",
]


def _create_order(rng: random.Random, customer: Customer, products: list[Product]) -> Order:
    status = rng.choices(list(OrderStatus), weights=[1, 2, 3, 6, 1, 1])[0]
    created = BASE_DATE + timedelta(days=rng.randint(0, 60), hours=rng.randint(0, 12))

    order = Order(
        customer=customer,
        status=status,
        shipping_address=f"Calle {rng.randint(1, 150)} # {rng.randint(1, 99)}-{rng.randint(1, 99)}, {customer.city}",
        created_at=created,
        total=Decimal(0),
    )
    for product in rng.sample(products, k=rng.randint(1, 3)):
        order.items.append(OrderItem(product=product, quantity=rng.randint(1, 2), unit_price=product.price))
    order.total = sum((i.subtotal for i in order.items), Decimal(0))

    # Dates and tracking number consistent with the status.
    if status in (OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.RETURNED):
        order.carrier = rng.choice(CARRIERS)
        order.tracking_number = f"{rng.randint(10**9, 10**10 - 1)}"
        order.shipped_at = created + timedelta(days=rng.randint(1, 3))
    if status in (OrderStatus.DELIVERED, OrderStatus.RETURNED):
        assert order.shipped_at is not None
        order.delivered_at = order.shipped_at + timedelta(days=rng.randint(1, 5))
    return order


def _create_ticket(rng: random.Random, customer: Customer, order: Order | None) -> Ticket:
    options = ISSUES_BY_STATUS[order.status] if order else ISSUES_WITHOUT_ORDER
    category, subject, description = rng.choice(options)
    # The ticket is opened after the order's last milestone (delivery, shipping or purchase).
    if order:
        reference = order.delivered_at or order.shipped_at or order.created_at
    else:
        reference = BASE_DATE + timedelta(days=rng.randint(0, 60))
    created = reference + timedelta(hours=rng.randint(2, 72))

    status = rng.choices(list(TicketStatus), weights=[4, 3, 2, 2])[0]
    updated = created + timedelta(hours=rng.randint(1, 72))
    ticket = Ticket(
        customer=customer,
        order=order,
        subject=subject,
        description=description,
        category=category,
        status=status,
        priority=rng.choices(list(TicketPriority), weights=[2, 4, 3, 1])[0],
        assigned_to=None if status == TicketStatus.OPEN else rng.choice(HUMAN_AGENTS),
        created_at=created,
        updated_at=updated,
        closed_at=updated if status == TicketStatus.CLOSED else None,
    )

    moment = created
    for i in range(rng.randint(0, 3)):
        moment += timedelta(hours=rng.randint(1, 12))
        from_support = i % 2 == 0
        ticket.comments.append(
            Comment(
                author=(ticket.assigned_to or "Soporte") if from_support else customer.name,
                content=rng.choice(SUPPORT_COMMENTS if from_support else CUSTOMER_COMMENTS),
                created_at=moment,
            )
        )
    return ticket


def seed(session: Session, n_orders: int = 40, n_tickets: int = 25, random_seed: int = 42) -> None:
    """Insert catalog, customers, orders, tickets and refunds. Deterministic for the same seed."""
    rng = random.Random(random_seed)

    customers = [Customer(name=n, email=e, city=c, created_at=BASE_DATE - timedelta(days=120)) for n, e, c in CUSTOMERS]
    products = [
        Product(sku=s, name=n, category=c, price=Decimal(p), stock=rng.randint(0, 50)) for s, n, c, p in PRODUCTS
    ]
    session.add_all(customers + products)

    orders = [_create_order(rng, rng.choice(customers), products) for _ in range(n_orders)]
    session.add_all(orders)

    # Every returned order has a refund.
    for order in orders:
        if order.status == OrderStatus.RETURNED:
            session.add(Refund(order=order, amount=order.total, reason="Devolución del producto",
                               status=rng.choice([RefundStatus.REQUESTED, RefundStatus.APPROVED]),
                               created_at=(order.delivered_at or order.created_at) + timedelta(days=3)))

    # ~80% of tickets are linked to an order of the same customer.
    for _ in range(n_tickets):
        if rng.random() < 0.8:
            order = rng.choice(orders)
            session.add(_create_ticket(rng, order.customer, order))
        else:
            session.add(_create_ticket(rng, rng.choice(customers), None))

    session.commit()


def reset_and_seed(engine: Engine = default_engine) -> None:
    """Drop every table, create them again and load the sample data."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session)
    _report(engine)


def seed_if_empty(engine: Engine = default_engine) -> bool:
    """Create any missing tables and load the data only if there are no customers. Deletes nothing.

    Meant for container startup: restarting it doesn't lose data. Returns True if it seeded.
    """
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        if session.scalar(select(func.count()).select_from(Customer)):
            print("The database already has data: not seeding.")
            return False
        seed(session)
    _report(engine)
    return True


def _report(engine: Engine) -> None:
    with Session(engine) as session:
        counts = {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (Customer, Product, Order, Ticket, Refund)
        }
    print(f"Seed done on {engine.url.render_as_string(hide_password=True)}: {counts}")


if __name__ == "__main__":
    if "--if-empty" in sys.argv[1:]:
        seed_if_empty()
    else:
        reset_and_seed()
