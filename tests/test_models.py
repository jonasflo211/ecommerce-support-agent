from collections.abc import Callable
from decimal import Decimal

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    AccionLog,
    CategoriaTicket,
    Cliente,
    Comentario,
    EstadoPedido,
    EstadoTicket,
    ItemPedido,
    Pedido,
    PrioridadTicket,
    Producto,
    Reembolso,
    Ticket,
)
from scripts.seed import seed


def _pedido(cliente: Cliente | None = None) -> Pedido:
    producto = Producto(sku="SKU-1", nombre="Prod", categoria="x", precio=Decimal("10000.50"), stock=5)
    pedido = Pedido(cliente=cliente or Cliente(nombre="T", email="t@t.co"), total=Decimal("20001.00"), direccion_envio="Calle 1")
    pedido.items.append(ItemPedido(producto=producto, cantidad=2, precio_unitario=producto.precio))
    return pedido


def test_ticket_valores_por_defecto(session: Session) -> None:
    ticket = Ticket(asunto="X", descripcion="Y", categoria=CategoriaTicket.OTRO, cliente=Cliente(nombre="T", email="t@t.co"))
    session.add(ticket)
    session.commit()

    assert ticket.estado == EstadoTicket.ABIERTO
    assert ticket.prioridad == PrioridadTicket.MEDIA
    assert ticket.pedido is None
    assert ticket.cerrado_en is None


def test_pedido_con_items_y_dinero_exacto(session: Session) -> None:
    pedido = _pedido()
    session.add(pedido)
    session.commit()
    session.expire_all()

    guardado = session.get(Pedido, pedido.id)
    assert guardado is not None
    assert guardado.estado == EstadoPedido.PENDIENTE_PAGO
    assert guardado.items[0].subtotal == Decimal("20001.00")
    assert isinstance(guardado.total, Decimal)


def test_borrar_ticket_borra_sus_comentarios(session: Session) -> None:
    ticket = Ticket(asunto="X", descripcion="Y", categoria=CategoriaTicket.OTRO, cliente=Cliente(nombre="T", email="t@t.co"))
    ticket.comentarios.append(Comentario(autor="a", contenido="c"))
    session.add(ticket)
    session.commit()

    session.delete(ticket)
    session.commit()
    assert session.scalar(select(func.count(Comentario.id))) == 0


def test_ticket_requiere_cliente_existente(session: Session) -> None:
    session.add(Ticket(asunto="X", descripcion="Y", categoria=CategoriaTicket.OTRO, cliente_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "objeto",
    [
        lambda: Producto(sku="S", nombre="N", categoria="c", precio=Decimal("-1")),
        lambda: Producto(sku="S", nombre="N", categoria="c", precio=Decimal("1"), stock=-1),
        lambda: Reembolso(pedido=_pedido(), monto=Decimal("0"), motivo="x"),
    ],
    ids=["precio_negativo", "stock_negativo", "reembolso_cero"],
)
def test_restricciones_de_negocio(session: Session, objeto: Callable[[], Base]) -> None:
    session.add(objeto())
    with pytest.raises(IntegrityError):
        session.commit()


def test_acciones_log_guarda_parametros_json(session: Session) -> None:
    session.add(AccionLog(accion="cerrar_ticket", ticket_id=1, parametros={"motivo": "resuelto"}))
    session.commit()
    log = session.scalars(select(AccionLog)).one()
    assert log.parametros == {"motivo": "resuelto"}
    assert log.exito is True


def test_seed_es_consistente(session: Session) -> None:
    seed(session, n_pedidos=30, n_tickets=20)

    assert session.scalar(select(func.count(Pedido.id))) == 30
    assert session.scalar(select(func.count(Ticket.id))) == 20

    for p in session.scalars(select(Pedido)):
        assert p.total == sum((i.subtotal for i in p.items), Decimal(0))
        enviado = p.estado in (EstadoPedido.ENVIADO, EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO)
        assert (p.numero_guia is not None) == enviado
        assert (p.entregado_en is not None) == (p.estado in (EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO))
        assert (len(p.reembolsos) == 1) == (p.estado == EstadoPedido.DEVUELTO)

    for t in session.scalars(select(Ticket)):
        assert (t.cerrado_en is not None) == (t.estado == EstadoTicket.CERRADO)
        assert (t.asignado_a is None) == (t.estado == EstadoTicket.ABIERTO)
        if t.pedido is not None:
            assert t.pedido.cliente_id == t.cliente_id
            assert t.creado_en > t.pedido.creado_en


def test_seed_es_determinista(engine: Engine) -> None:
    def resumen() -> list[tuple[object, ...]]:
        with Session(engine) as s:
            seed(s, n_pedidos=15, n_tickets=10)
            filas = [(t.asunto, t.estado, t.pedido_id) for t in s.scalars(select(Ticket).order_by(Ticket.id))]
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        return filas

    assert resumen() == resumen()


def test_poblar_si_vacia_no_borra_datos(engine: Engine) -> None:
    from scripts.seed import poblar_si_vacia

    assert poblar_si_vacia(engine) is True
    with Session(engine) as s:
        s.add(Cliente(nombre="Nuevo", email="nuevo@test.co"))
        s.commit()
        total = s.scalar(select(func.count()).select_from(Cliente))

    assert poblar_si_vacia(engine) is False  # ya hay datos: no siembra ni borra
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Cliente)) == total
