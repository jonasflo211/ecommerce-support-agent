import json
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.ejecutor import ejecutar
from app.agent.tools import TOOLS, definiciones
from app.db.models import (
    CategoriaTicket,
    Cliente,
    Comentario,
    EstadoPedido,
    EstadoReembolso,
    ItemPedido,
    Pedido,
    Producto,
    Reembolso,
    Ticket,
    ahora,
)
from scripts.seed import seed


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _pedido(db: Session, estado: EstadoPedido, total: str = "100000.00") -> Pedido:
    """Pedido propio con fechas de hoy, para no depender de las del seed."""
    producto = db.scalars(select(Producto).where(Producto.stock >= 2)).first()
    assert producto is not None
    entregado = estado in (EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO)
    pedido = Pedido(cliente_id=1, estado=estado, total=Decimal(total), direccion_envio="Calle 1",
                    entregado_en=ahora() if entregado else None)
    pedido.items.append(ItemPedido(producto_id=producto.id, cantidad=2, precio_unitario=producto.precio))
    db.add(pedido)
    db.commit()
    return pedido


# ---------------------------------------------------------------- definiciones


def test_definiciones_validas_para_la_api() -> None:
    defs = definiciones()
    assert len({d["name"] for d in defs}) == len(defs) == len(TOOLS)
    for d in defs:
        assert set(d) == {"name", "description", "input_schema"}
        assert len(d["description"]) > 40, f"{d['name']}: la descripción debe decir cuándo usarla"
        schema = d["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert "title" not in json.dumps(schema)
        assert "$ref" not in json.dumps(schema)  # autocontenido para modelos locales


def test_montos_viajan_como_string() -> None:
    schema = next(d for d in definiciones() if d["name"] == "solicitar_reembolso")["input_schema"]
    assert schema["properties"]["monto"]["type"] == "string"


# ---------------------------------------------------------------- validación de entrada


def test_tool_inexistente(db: Session) -> None:
    r = ejecutar(db, "borrar_todo", {})
    assert not r.ok
    assert "no existe" in (r.error or "")


@pytest.mark.parametrize(("entrada", "fragmento"), [
    ({"pedido_id": 1, "monto": "abc", "motivo": "x"}, "monto"),
    ({"pedido_id": 1, "monto": "10.999", "motivo": "x"}, "monto"),
    ({"pedido_id": 1, "monto": "10.00"}, "motivo"),
    ({"pedido_id": 1, "monto": "10.00", "motivo": "x", "inventado": 1}, "inventado"),
])
def test_entrada_invalida_no_ejecuta(db: Session, entrada: dict[str, Any], fragmento: str) -> None:
    antes = db.scalar(select(Reembolso.id).order_by(Reembolso.id.desc()))
    r = ejecutar(db, "solicitar_reembolso", entrada)
    assert not r.ok
    assert fragmento in (r.error or "")
    assert db.scalar(select(Reembolso.id).order_by(Reembolso.id.desc())) == antes


def test_buscar_cliente_requiere_un_criterio(db: Session) -> None:
    assert not ejecutar(db, "buscar_cliente", {}).ok
    cliente = db.get(Cliente, 1)
    assert cliente is not None
    r = ejecutar(db, "buscar_cliente", {"nombre": cliente.nombre.split()[0].lower()})
    assert r.ok
    assert cliente.id in [c["id"] for c in r.datos]


# ---------------------------------------------------------------- confirmación


def test_accion_destructiva_sin_confirmar_no_se_ejecuta(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.PAGADO)
    r = ejecutar(db, "cancelar_pedido", {"pedido_id": pedido.id, "motivo": "Se arrepintió"})
    assert r.pendiente_confirmacion
    assert "pendiente_confirmacion" in r.a_contenido()
    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.PAGADO


def test_accion_destructiva_confirmada(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.PAGADO)
    stock_antes = pedido.items[0].producto.stock
    r = ejecutar(db, "cancelar_pedido", {"pedido_id": pedido.id, "motivo": "Se arrepintió"}, confirmado=True)
    assert r.ok
    assert r.datos["estado"] == "cancelado"
    assert pedido.items[0].producto.stock == stock_antes + 2


def test_confirmacion_de_reembolso_depende_del_monto(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.ENTREGADO, total="900000.00")
    pequeno = ejecutar(db, "solicitar_reembolso", {"pedido_id": pedido.id, "monto": "50000.00", "motivo": "x"})
    assert pequeno.ok
    assert pequeno.datos["monto"] == "50000.00"

    grande = {"pedido_id": pedido.id, "monto": "600000.00", "motivo": "x"}
    assert ejecutar(db, "solicitar_reembolso", grande).pendiente_confirmacion
    assert ejecutar(db, "solicitar_reembolso", grande, confirmado=True).ok


# ---------------------------------------------------------------- reglas a través de las tools


def test_error_de_regla_vuelve_como_mensaje(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.PAGADO)
    r = ejecutar(db, "solicitar_reembolso", {"pedido_id": pedido.id, "monto": "10.00", "motivo": "x"})
    assert not r.ok
    assert "entregados" in json.loads(r.a_contenido())["error"]
    # La sesión sigue usable después del error.
    assert ejecutar(db, "consultar_pedido", {"pedido_id": pedido.id}).ok


def test_no_cierra_ticket_con_reembolso_pendiente_ni_deja_comentario(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.ENTREGADO)
    ticket = Ticket(cliente_id=1, pedido_id=pedido.id, asunto="x", descripcion="y",
                    categoria=CategoriaTicket.REEMBOLSO)
    db.add(ticket)
    db.commit()
    db.add(Reembolso(pedido_id=pedido.id, ticket_id=ticket.id, monto=Decimal("10.00"), motivo="x"))
    db.commit()

    r = ejecutar(db, "cerrar_ticket", {"ticket_id": ticket.id, "resolucion": "Listo"}, confirmado=True)
    assert not r.ok
    assert db.scalars(select(Comentario).where(Comentario.ticket_id == ticket.id)).all() == []


def test_rechazar_reembolso_comenta_en_el_ticket(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.ENTREGADO)
    ticket = Ticket(cliente_id=1, pedido_id=pedido.id, asunto="x", descripcion="y",
                    categoria=CategoriaTicket.REEMBOLSO)
    db.add(ticket)
    db.commit()
    reembolso = Reembolso(pedido_id=pedido.id, ticket_id=ticket.id, monto=Decimal("10.00"), motivo="x")
    db.add(reembolso)
    db.commit()

    r = ejecutar(db, "rechazar_reembolso", {"reembolso_id": reembolso.id, "motivo": "Fuera de política"},
                 confirmado=True)
    assert r.ok
    assert reembolso.estado == EstadoReembolso.RECHAZADO
    assert "Fuera de política" in ticket.comentarios[-1].contenido
    # Sin reembolsos pendientes, ahora sí se puede cerrar.
    assert ejecutar(db, "cerrar_ticket", {"ticket_id": ticket.id, "resolucion": "Rechazado"}, confirmado=True).ok


def test_consultar_pedido_informa_plazo_y_disponible(db: Session) -> None:
    pedido = _pedido(db, EstadoPedido.ENTREGADO, total="300000.00")
    ejecutar(db, "solicitar_reembolso", {"pedido_id": pedido.id, "monto": "100000.00", "motivo": "x"})

    r = ejecutar(db, "consultar_pedido", {"pedido_id": pedido.id})
    assert r.ok
    assert r.datos["disponible_para_reembolso"] == "200000.00"
    assert r.datos["reembolsable_hasta"] is not None
    assert r.datos["reembolsable_hoy"] is True
    assert r.datos["items"][0]["producto"]
    json.loads(r.a_contenido())  # serializable para el tool_result


def test_actualizar_ticket_no_permite_cerrar(db: Session) -> None:
    ticket = db.scalars(select(Ticket)).first()
    assert ticket is not None
    r = ejecutar(db, "actualizar_ticket", {"ticket_id": ticket.id, "estado": "cerrado"})
    assert not r.ok
