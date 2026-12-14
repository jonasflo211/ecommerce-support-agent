"""Pobla la base de datos con datos de ejemplo reproducibles de una tienda online.

Uso:
    uv run python -m scripts.seed              # borra todo y vuelve a sembrar
    uv run python -m scripts.seed --si-vacia   # solo siembra si la base está vacía (no borra nada)
"""

import random
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    CategoriaTicket,
    Cliente,
    Comentario,
    EstadoPedido,
    EstadoReembolso,
    EstadoTicket,
    ItemPedido,
    Pedido,
    PrioridadTicket,
    Producto,
    Reembolso,
    Ticket,
)
from app.db.session import engine as engine_default

# Fecha de referencia fija para que el seed no dependa del día en que se ejecuta.
FECHA_BASE = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)

CLIENTES: list[tuple[str, str, str]] = [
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

# (sku, nombre, categoría, precio en COP)
PRODUCTOS: list[tuple[str, str, str, int]] = [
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

TRANSPORTADORAS: list[str] = ["Servientrega", "Coordinadora", "Interrapidísimo", "Envía"]
AGENTES_HUMANOS: list[str] = ["Ana Pérez", "Luis Moreno", "Camila Vargas"]

# Qué tickets tienen sentido según el estado del pedido: (categoría, asunto, descripción).
PROBLEMAS_POR_ESTADO: dict[EstadoPedido, list[tuple[CategoriaTicket, str, str]]] = {
    EstadoPedido.PENDIENTE_PAGO: [
        (CategoriaTicket.PAGO, "El pago con PSE no se confirma", "Pagué por PSE y el pedido sigue como pendiente de pago."),
        (CategoriaTicket.PAGO, "Tarjeta rechazada", "Mi tarjeta es rechazada al finalizar la compra aunque tiene cupo."),
    ],
    EstadoPedido.PAGADO: [
        (CategoriaTicket.ENVIO, "¿Cuándo despachan mi pedido?", "Pagué hace varios días y todavía no tengo número de guía."),
        (CategoriaTicket.OTRO, "Quiero cambiar la dirección de envío", "Me mudé y necesito que el pedido llegue a otra dirección."),
    ],
    EstadoPedido.ENVIADO: [
        (CategoriaTicket.ENVIO, "Mi pedido no avanza en la transportadora", "La guía lleva cuatro días sin movimiento."),
        (CategoriaTicket.ENVIO, "La transportadora dice entregado pero no lo recibí", "El rastreo indica entregado y nadie recibió el paquete."),
    ],
    EstadoPedido.ENTREGADO: [
        (CategoriaTicket.PRODUCTO_DEFECTUOSO, "Producto llegó dañado", "La caja llegó golpeada y el producto no enciende."),
        (CategoriaTicket.DEVOLUCION, "Quiero devolver un producto", "La talla no me quedó, quiero hacer la devolución."),
        (CategoriaTicket.PRODUCTO_DEFECTUOSO, "Falta un artículo en el pedido", "Pedí dos productos y en la caja solo venía uno."),
    ],
    EstadoPedido.CANCELADO: [
        (CategoriaTicket.REEMBOLSO, "No me han devuelto el dinero", "Cancelé el pedido hace una semana y el reembolso no aparece."),
    ],
    EstadoPedido.DEVUELTO: [
        (CategoriaTicket.REEMBOLSO, "Estado de mi reembolso", "Ya devolví el producto, ¿cuándo me reembolsan?"),
    ],
}

PROBLEMAS_SIN_PEDIDO: list[tuple[CategoriaTicket, str, str]] = [
    (CategoriaTicket.CUENTA, "No puedo iniciar sesión", "Al ingresar aparece 'contraseña inválida' aunque la acabo de cambiar."),
    (CategoriaTicket.CUENTA, "Cambiar el correo de mi cuenta", "Quiero actualizar el correo asociado a mi cuenta."),
    (CategoriaTicket.OTRO, "¿Hacen envíos internacionales?", "Quisiera saber si envían a Ecuador."),
]

COMENTARIOS_SOPORTE: list[str] = [
    "Estamos revisando tu caso, te contamos en breve.",
    "¿Puedes enviarnos una foto del producto o del empaque?",
    "Escalamos el caso con la transportadora.",
    "Ya aplicamos la solución, por favor confirma.",
]
COMENTARIOS_CLIENTE: list[str] = [
    "Adjunto la foto solicitada.",
    "Sigue igual, ¿alguna novedad?",
    "Perfecto, muchas gracias.",
    "Necesito una respuesta pronto por favor.",
]


def _crear_pedido(rng: random.Random, cliente: Cliente, productos: list[Producto]) -> Pedido:
    estado = rng.choices(list(EstadoPedido), weights=[1, 2, 3, 6, 1, 1])[0]
    creado = FECHA_BASE + timedelta(days=rng.randint(0, 60), hours=rng.randint(0, 12))

    pedido = Pedido(
        cliente=cliente,
        estado=estado,
        direccion_envio=f"Calle {rng.randint(1, 150)} # {rng.randint(1, 99)}-{rng.randint(1, 99)}, {cliente.ciudad}",
        creado_en=creado,
        total=Decimal(0),
    )
    for producto in rng.sample(productos, k=rng.randint(1, 3)):
        pedido.items.append(ItemPedido(producto=producto, cantidad=rng.randint(1, 2), precio_unitario=producto.precio))
    pedido.total = sum((i.subtotal for i in pedido.items), Decimal(0))

    # Fechas y guía coherentes con el estado.
    if estado in (EstadoPedido.ENVIADO, EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO):
        pedido.transportadora = rng.choice(TRANSPORTADORAS)
        pedido.numero_guia = f"{rng.randint(10**9, 10**10 - 1)}"
        pedido.enviado_en = creado + timedelta(days=rng.randint(1, 3))
    if estado in (EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO):
        assert pedido.enviado_en is not None
        pedido.entregado_en = pedido.enviado_en + timedelta(days=rng.randint(1, 5))
    return pedido


def _crear_ticket(rng: random.Random, cliente: Cliente, pedido: Pedido | None) -> Ticket:
    opciones = PROBLEMAS_POR_ESTADO[pedido.estado] if pedido else PROBLEMAS_SIN_PEDIDO
    categoria, asunto, descripcion = rng.choice(opciones)
    # El ticket se abre después del último hito del pedido (entrega, envío o compra).
    if pedido:
        referencia = pedido.entregado_en or pedido.enviado_en or pedido.creado_en
    else:
        referencia = FECHA_BASE + timedelta(days=rng.randint(0, 60))
    creado = referencia + timedelta(hours=rng.randint(2, 72))

    estado = rng.choices(list(EstadoTicket), weights=[4, 3, 2, 2])[0]
    actualizado = creado + timedelta(hours=rng.randint(1, 72))
    ticket = Ticket(
        cliente=cliente,
        pedido=pedido,
        asunto=asunto,
        descripcion=descripcion,
        categoria=categoria,
        estado=estado,
        prioridad=rng.choices(list(PrioridadTicket), weights=[2, 4, 3, 1])[0],
        asignado_a=None if estado == EstadoTicket.ABIERTO else rng.choice(AGENTES_HUMANOS),
        creado_en=creado,
        actualizado_en=actualizado,
        cerrado_en=actualizado if estado == EstadoTicket.CERRADO else None,
    )

    momento = creado
    for i in range(rng.randint(0, 3)):
        momento += timedelta(hours=rng.randint(1, 12))
        es_soporte = i % 2 == 0
        ticket.comentarios.append(
            Comentario(
                autor=(ticket.asignado_a or "Soporte") if es_soporte else cliente.nombre,
                contenido=rng.choice(COMENTARIOS_SOPORTE if es_soporte else COMENTARIOS_CLIENTE),
                creado_en=momento,
            )
        )
    return ticket


def seed(session: Session, n_pedidos: int = 40, n_tickets: int = 25, semilla: int = 42) -> None:
    """Inserta catálogo, clientes, pedidos, tickets y reembolsos. Determinista para una misma semilla."""
    rng = random.Random(semilla)

    clientes = [Cliente(nombre=n, email=e, ciudad=c, creado_en=FECHA_BASE - timedelta(days=120)) for n, e, c in CLIENTES]
    productos = [
        Producto(sku=s, nombre=n, categoria=c, precio=Decimal(p), stock=rng.randint(0, 50)) for s, n, c, p in PRODUCTOS
    ]
    session.add_all(clientes + productos)

    pedidos = [_crear_pedido(rng, rng.choice(clientes), productos) for _ in range(n_pedidos)]
    session.add_all(pedidos)

    # Todo pedido devuelto tiene un reembolso asociado.
    for pedido in pedidos:
        if pedido.estado == EstadoPedido.DEVUELTO:
            session.add(Reembolso(pedido=pedido, monto=pedido.total, motivo="Devolución del producto",
                                  estado=rng.choice([EstadoReembolso.SOLICITADO, EstadoReembolso.APROBADO]),
                                  creado_en=(pedido.entregado_en or pedido.creado_en) + timedelta(days=3)))

    # ~80 % de los tickets están ligados a un pedido del mismo cliente.
    for _ in range(n_tickets):
        if rng.random() < 0.8:
            pedido = rng.choice(pedidos)
            session.add(_crear_ticket(rng, pedido.cliente, pedido))
        else:
            session.add(_crear_ticket(rng, rng.choice(clientes), None))

    session.commit()


def reiniciar_y_poblar(engine: Engine = engine_default) -> None:
    """Borra todas las tablas, las recrea y carga los datos de ejemplo."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session)
    _reportar(engine)


def poblar_si_vacia(engine: Engine = engine_default) -> bool:
    """Crea las tablas que falten y carga los datos solo si no hay clientes. No borra nada.

    Pensado para el arranque del contenedor: reiniciarlo no pierde los datos. Devuelve True si sembró.
    """
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        if session.scalar(select(func.count()).select_from(Cliente)):
            print("La base ya tiene datos: no se siembra.")
            return False
        seed(session)
    _reportar(engine)
    return True


def _reportar(engine: Engine) -> None:
    with Session(engine) as session:
        conteos = {
            modelo.__tablename__: session.scalar(select(func.count()).select_from(modelo))
            for modelo in (Cliente, Producto, Pedido, Ticket, Reembolso)
        }
    print(f"Seed listo en {engine.url.render_as_string(hide_password=True)}: {conteos}")


if __name__ == "__main__":
    if "--si-vacia" in sys.argv[1:]:
        poblar_si_vacia()
    else:
        reiniciar_y_poblar()
