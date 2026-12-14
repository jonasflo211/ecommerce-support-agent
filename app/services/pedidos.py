from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Cliente, EstadoPedido, ItemPedido, Pedido, Producto, ahora
from app.schemas import PedidoActualizar, PedidoCrear
from app.services import Conflicto, ErrorServicio
from app.services.comun import aplicar_cambios, obtener_o_404
from app.services.reglas import validar_transicion_pedido


def listar(db: Session, *, cliente_id: int | None = None, estado: EstadoPedido | None = None,
           limite: int = 50, offset: int = 0) -> Sequence[Pedido]:
    q = select(Pedido).order_by(Pedido.id).limit(limite).offset(offset)
    if cliente_id is not None:
        q = q.where(Pedido.cliente_id == cliente_id)
    if estado is not None:
        q = q.where(Pedido.estado == estado)
    return db.scalars(q).all()


def obtener(db: Session, pedido_id: int) -> Pedido:
    return obtener_o_404(db, Pedido, pedido_id, "Pedido")


def crear(db: Session, datos: PedidoCrear) -> Pedido:
    """Crea el pedido congelando el precio actual de cada producto y descontando stock."""
    obtener_o_404(db, Cliente, datos.cliente_id, "Cliente")
    pedido = Pedido(cliente_id=datos.cliente_id, direccion_envio=datos.direccion_envio, total=Decimal("0"))

    total = Decimal("0")
    for item in datos.items:
        producto = obtener_o_404(db, Producto, item.producto_id, "Producto")
        if not producto.activo:
            raise ErrorServicio(f"El producto {producto.sku} no está activo")
        if producto.stock < item.cantidad:
            raise Conflicto(f"Stock insuficiente de {producto.sku}: hay {producto.stock}, se piden {item.cantidad}")
        producto.stock -= item.cantidad
        pedido.items.append(
            ItemPedido(producto_id=producto.id, cantidad=item.cantidad, precio_unitario=producto.precio)
        )
        total += producto.precio * item.cantidad

    pedido.total = total
    db.add(pedido)
    db.commit()
    return pedido


def actualizar(db: Session, pedido_id: int, datos: PedidoActualizar) -> Pedido:
    pedido = obtener(db, pedido_id)
    estado_anterior = pedido.estado
    if datos.estado is not None:
        validar_transicion_pedido(estado_anterior, datos.estado)
    aplicar_cambios(pedido, datos)
    if datos.estado == EstadoPedido.ENVIADO and pedido.enviado_en is None:
        pedido.enviado_en = ahora()
    if datos.estado == EstadoPedido.ENTREGADO and pedido.entregado_en is None:
        pedido.entregado_en = ahora()
    if datos.estado == EstadoPedido.CANCELADO and estado_anterior != EstadoPedido.CANCELADO:
        _devolver_stock(pedido)
    db.commit()
    return pedido


def cancelar(db: Session, pedido_id: int) -> Pedido:
    """Cancela un pedido aún no enviado y devuelve su stock al inventario."""
    return actualizar(db, pedido_id, PedidoActualizar(estado=EstadoPedido.CANCELADO))


def _devolver_stock(pedido: Pedido) -> None:
    for item in pedido.items:
        item.producto.stock += item.cantidad
