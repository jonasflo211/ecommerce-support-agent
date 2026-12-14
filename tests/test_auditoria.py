"""Fase 5: cada acción del agente queda en acciones_log y en la respuesta, con su estado real."""

from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agente import Agente
from app.agent.cli import _resumen_acciones
from app.agent.proveedores.claude import ProveedorClaude
from app.db.models import AccionLog, EstadoPedido, ItemPedido, Pedido, Producto, Ticket
from scripts.seed import seed
from tests.test_agente import ClienteFalso, respuesta, texto, tool


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _agente(db: Session, *respuestas: SimpleNamespace) -> Agente:
    return Agente(db, ProveedorClaude(cliente=cast(anthropic.Anthropic, ClienteFalso(*respuestas))))


def _pedido_pagado(db: Session) -> Pedido:
    producto = db.scalars(select(Producto).where(Producto.stock >= 1)).first()
    assert producto is not None
    pedido = Pedido(cliente_id=1, estado=EstadoPedido.PAGADO, total=producto.precio, direccion_envio="Calle 1")
    pedido.items.append(ItemPedido(producto_id=producto.id, cantidad=1, precio_unitario=producto.precio))
    db.add(pedido)
    db.commit()
    return pedido


def _log(db: Session) -> list[AccionLog]:
    return list(db.scalars(select(AccionLog).order_by(AccionLog.id)))


def test_consulta_queda_registrada_con_su_instruccion(db: Session) -> None:
    agente = _agente(db, respuesta(tool("t1", "consultar_pedido", pedido_id=3)), respuesta(texto("ok")))
    r = agente.enviar("¿cómo va el pedido 3?")

    [log] = _log(db)
    assert (log.accion, log.pedido_id, log.exito, log.requirio_confirmacion) == ("consultar_pedido", 3, True, False)
    assert log.parametros == {"pedido_id": 3}
    assert log.instruccion_original == "¿cómo va el pedido 3?"
    assert [(a.nombre, a.estado, a.modifica) for a in r.acciones] == [("consultar_pedido", "ejecutada", False)]


def test_accion_fallida_se_registra_como_no_exitosa(db: Session) -> None:
    agente = _agente(db, respuesta(tool("t1", "consultar_pedido", pedido_id=99999)), respuesta(texto("no existe")))
    r = agente.enviar("pedido 99999")

    [log] = _log(db)
    assert log.exito is False
    assert "no existe" in (log.resultado or "")
    assert r.acciones[0].estado == "fallida"


def test_accion_confirmada_registra_que_requirio_confirmacion(db: Session) -> None:
    pedido = _pedido_pagado(db)
    agente = _agente(db, respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x")),
                     respuesta(texto("Cancelado")))
    pausa = agente.enviar(f"cancela el {pedido.id}")
    assert _log(db) == []  # nada se registra mientras espera la decisión

    r = agente.resolver({"c1": True})
    [log] = _log(db)
    assert (log.accion, log.pedido_id, log.exito, log.requirio_confirmacion) == ("cancelar_pedido", pedido.id, True, True)
    assert log.instruccion_original == f"cancela el {pedido.id}"
    assert pausa.acciones == []
    assert [(a.estado, a.requirio_confirmacion) for a in r.acciones] == [("ejecutada", True)]


def test_accion_rechazada_tambien_se_registra(db: Session) -> None:
    pedido = _pedido_pagado(db)
    agente = _agente(db, respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x")),
                     respuesta(texto("El pedido 7 ha sido cancelado.")))  # el modelo miente
    agente.enviar("cancela")
    r = agente.resolver({"c1": False})

    [log] = _log(db)
    assert (log.exito, log.requirio_confirmacion) == (False, True)
    assert (log.resultado or "").startswith("Rechazada")
    # La CLI muestra la verdad del sistema, aunque el modelo diga otra cosa.
    assert r.acciones[0].estado == "rechazada"
    assert "⛔ cancelar_pedido rechazada" in _resumen_acciones(r)


def test_rechazo_por_nueva_instruccion_guarda_la_instruccion_anterior(db: Session) -> None:
    pedido = _pedido_pagado(db)
    agente = _agente(db, respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x")),
                     respuesta(texto("ok")))
    agente.enviar("cancela el pedido")
    r = agente.enviar("mejor no")

    [log] = _log(db)
    assert log.instruccion_original == "cancela el pedido"
    assert r.acciones[0].estado == "rechazada"


def test_crear_ticket_registra_el_id_del_ticket_creado(db: Session) -> None:
    agente = _agente(db, respuesta(tool("t1", "crear_ticket", cliente_id=1, asunto="x", descripcion="y",
                                        categoria="envio")),
                     respuesta(texto("Creado")))
    agente.enviar("abre un ticket")
    [log] = _log(db)
    ultimo = db.scalars(select(Ticket).order_by(Ticket.id.desc())).first()
    assert ultimo is not None
    assert log.ticket_id == ultimo.id


def test_resumen_omite_consultas_exitosas(db: Session) -> None:
    agente = _agente(db, respuesta(tool("t1", "consultar_pedido", pedido_id=1)), respuesta(texto("ok")))
    assert _resumen_acciones(agente.enviar("pedido 1")) == ""


def test_endpoint_de_auditoria(client: TestClient, engine: Any) -> None:
    with Session(engine) as db:
        _agente(db, respuesta(tool("a", "consultar_pedido", pedido_id=1), tool("b", "consultar_pedido", pedido_id=99999)),
                respuesta(texto("ok"))).enviar("revisa")

    todas = client.get("/acciones").json()
    assert len(todas) == 2
    assert todas[0]["id"] > todas[1]["id"]  # más reciente primero
    fallidas = client.get("/acciones", params={"exito": False}).json()
    assert [a["pedido_id"] for a in fallidas] == [99999]
    assert fallidas[0]["instruccion_original"] == "revisa"
