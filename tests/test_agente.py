"""Loop del agente con el proveedor Claude y un cliente HTTP falso: respuestas guionadas, sin red ni tokens.

Verifica tanto el loop (confirmaciones, errores) como que los mensajes salgan en el formato de la API de Claude.
"""

import copy
import json
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import agente as modulo_agente
from app.agent.agente import Agente
from app.agent.proveedores import MensajeUsuario
from app.agent.proveedores.claude import ProveedorClaude
from app.db.models import EstadoPedido, ItemPedido, Pedido, Producto, Ticket
from scripts.seed import seed


def texto(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def tool(id_: str, nombre: str, **entrada: Any) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id_, name=nombre, input=entrada)


def respuesta(*bloques: SimpleNamespace, stop: str | None = None) -> SimpleNamespace:
    usa_tools = any(b.type == "tool_use" for b in bloques)
    return SimpleNamespace(content=list(bloques), stop_reason=stop or ("tool_use" if usa_tools else "end_turn"))


class ClienteFalso:
    """Imita client.beta.messages.create: devuelve las respuestas en orden y guarda cada request."""

    def __init__(self, *respuestas: SimpleNamespace) -> None:
        self._respuestas = list(respuestas)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(copy.deepcopy(kwargs))
        return self._respuestas.pop(0)

    def tool_results(self, n_request: int) -> list[dict[str, Any]]:
        """Bloques tool_result del último mensaje de usuario enviado en el request n."""
        contenido = self.requests[n_request]["messages"][-1]["content"]
        return [b for b in contenido if isinstance(b, dict) and b.get("type") == "tool_result"]


def _agente(db: Session, cliente: ClienteFalso) -> Agente:
    """Agente con el proveedor Claude real, pero con el cliente HTTP falso."""
    return Agente(db, ProveedorClaude(cliente=cast(anthropic.Anthropic, cliente)))


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _pedido_pagado(db: Session) -> Pedido:
    producto = db.scalars(select(Producto).where(Producto.stock >= 1)).first()
    assert producto is not None
    pedido = Pedido(cliente_id=1, estado=EstadoPedido.PAGADO, total=producto.precio, direccion_envio="Calle 1")
    pedido.items.append(ItemPedido(producto_id=producto.id, cantidad=1, precio_unitario=producto.precio))
    db.add(pedido)
    db.commit()
    return pedido


# ---------------------------------------------------------------- request a la API


def test_request_lleva_modelo_tools_y_cache(db: Session) -> None:
    cliente = ClienteFalso(respuesta(texto("Hola")))
    r = _agente(db, cliente).enviar("hola")
    assert r.texto == "Hola"
    req = cliente.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["cache_control"] == {"type": "ephemeral"}
    assert req["fallbacks"] == "default"
    assert {t["name"] for t in req["tools"]} >= {"consultar_pedido", "cancelar_pedido"}
    assert "thinking" not in req  # en Opus 5.5 el razonamiento va siempre; se controla con effort


# ---------------------------------------------------------------- loop con tools


def test_consulta_y_respuesta_final(db: Session) -> None:
    pedido = db.scalars(select(Pedido)).first()
    assert pedido is not None
    cliente = ClienteFalso(
        respuesta(texto("Lo reviso."), tool("t1", "consultar_pedido", pedido_id=pedido.id)),
        respuesta(texto(f"El pedido {pedido.id} está {pedido.estado}.")),
    )
    r = _agente(db, cliente).enviar(f"¿cómo va el pedido {pedido.id}?")

    assert not r.esperando_confirmacion
    assert str(pedido.estado) in r.texto
    [resultado] = cliente.tool_results(1)
    assert resultado["tool_use_id"] == "t1"
    assert json.loads(resultado["content"])["id"] == pedido.id


def test_llamadas_en_paralelo_vuelven_en_un_solo_mensaje(db: Session) -> None:
    cliente = ClienteFalso(
        respuesta(tool("a", "consultar_pedido", pedido_id=1), tool("b", "consultar_ticket", ticket_id=1)),
        respuesta(texto("Listo")),
    )
    _agente(db, cliente).enviar("revisa el pedido 1 y el ticket 1")
    assert [r["tool_use_id"] for r in cliente.tool_results(1)] == ["a", "b"]


def test_error_de_tool_vuelve_como_is_error(db: Session) -> None:
    cliente = ClienteFalso(
        respuesta(tool("t1", "consultar_pedido", pedido_id=99999)),
        respuesta(texto("Ese pedido no existe.")),
    )
    _agente(db, cliente).enviar("pedido 99999")
    [resultado] = cliente.tool_results(1)
    assert resultado["is_error"] is True
    assert "no existe" in resultado["content"]


# ---------------------------------------------------------------- confirmación humana


def test_accion_destructiva_pausa_el_loop_sin_ejecutar(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(respuesta(texto("Voy a cancelarlo."),
                                     tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="arrepentido")))
    r = _agente(db, cliente).enviar(f"cancela el pedido {pedido.id}")

    assert r.esperando_confirmacion
    assert [(p.tool_use_id, p.nombre) for p in r.pendientes] == [("c1", "cancelar_pedido")]
    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.PAGADO
    assert len(cliente.requests) == 1  # no siguió llamando al modelo


def test_confirmada_se_ejecuta_y_el_loop_sigue(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(
        respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="arrepentido")),
        respuesta(texto("Pedido cancelado.")),
    )
    agente = _agente(db, cliente)
    agente.enviar(f"cancela el pedido {pedido.id}")
    r = agente.resolver({"c1": True})

    assert r.texto == "Pedido cancelado."
    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.CANCELADO
    [resultado] = cliente.tool_results(1)
    assert "is_error" not in resultado


def test_rechazada_no_se_ejecuta_y_el_modelo_lo_sabe(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(
        respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="arrepentido")),
        respuesta(texto("Entendido, no lo cancelo.")),
    )
    agente = _agente(db, cliente)
    agente.enviar(f"cancela el pedido {pedido.id}")
    agente.resolver({"c1": False})

    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.PAGADO
    [resultado] = cliente.tool_results(1)
    assert resultado["is_error"] is True
    assert "rechazó" in resultado["content"]


def test_mezcla_de_lectura_y_accion_pendiente_en_el_mismo_turno(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(
        respuesta(tool("l1", "consultar_pedido", pedido_id=pedido.id),
                  tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x")),
        respuesta(texto("Hecho.")),
    )
    agente = _agente(db, cliente)
    r = agente.enviar("consulta y cancela")
    assert [p.tool_use_id for p in r.pendientes] == ["c1"]

    agente.resolver({"c1": True})
    # La lectura ya hecha y la acción confirmada viajan juntas, en el orden de las llamadas.
    assert [b["tool_use_id"] for b in cliente.tool_results(1)] == ["l1", "c1"]


def test_nueva_instruccion_con_pendientes_las_cuenta_como_no_aprobadas(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(
        respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x")),
        respuesta(texto("Ok, no cancelo; reviso el ticket.")),
    )
    agente = _agente(db, cliente)
    agente.enviar("cancela")
    agente.enviar("mejor no, revisa el ticket 1")

    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.PAGADO
    ultimo = cliente.requests[1]["messages"][-1]["content"]
    assert ultimo[0]["type"] == "tool_result" and ultimo[0]["is_error"] is True
    assert ultimo[-1] == {"type": "text", "text": "mejor no, revisa el ticket 1"}


def test_resolver_exige_decidir_todas_las_pendientes(db: Session) -> None:
    pedido = _pedido_pagado(db)
    ticket = db.scalars(select(Ticket)).first()
    assert ticket is not None
    cliente = ClienteFalso(respuesta(
        tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x"),
        tool("c2", "cerrar_ticket", ticket_id=ticket.id, resolucion="x"),
    ))
    agente = _agente(db, cliente)
    agente.enviar("cancela y cierra")
    with pytest.raises(ValueError, match="c2"):
        agente.resolver({"c1": True})
    with pytest.raises(RuntimeError):
        _agente(db, ClienteFalso()).resolver({})


def test_reembolso_pequeno_no_pide_confirmacion(db: Session) -> None:
    pedido = db.scalars(select(Pedido)).first()
    assert pedido is not None
    cliente = ClienteFalso(
        respuesta(tool("r1", "solicitar_reembolso", pedido_id=pedido.id, monto="1000.00", motivo="x")),
        respuesta(texto("Listo")),
    )
    r = _agente(db, cliente).enviar("reembolsa 1000")
    # No pidió confirmación (aunque la regla de plazo pueda rechazarlo: eso vuelve como error al modelo).
    assert not r.esperando_confirmacion


# ---------------------------------------------------------------- salidas anómalas


def test_max_tokens_no_ejecuta_tools_ni_rompe_el_historial(db: Session) -> None:
    pedido = _pedido_pagado(db)
    cliente = ClienteFalso(
        respuesta(tool("c1", "cancelar_pedido", pedido_id=pedido.id, motivo="x"), stop="max_tokens"),
        respuesta(texto("ok")),
    )
    agente = _agente(db, cliente)
    r = agente.enviar("cancela")
    assert not r.esperando_confirmacion
    assert "cortó" in r.texto
    # El turno truncado no quedó en el historial: no hay tool_use huérfano.
    assert all(isinstance(m, MensajeUsuario) for m in agente.historial)
    agente.enviar("sigue")
    assert cliente.requests[1]["messages"][-1]["content"] == "sigue"


def test_refusal(db: Session) -> None:
    cliente = ClienteFalso(respuesta(stop="refusal"))
    r = _agente(db, cliente).enviar("algo")
    assert "no pudo" in r.texto


def test_limite_de_iteraciones(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modulo_agente, "MAX_ITERACIONES", 3)
    cliente = ClienteFalso(*[respuesta(tool(f"t{i}", "consultar_ticket", ticket_id=1)) for i in range(3)])
    r = _agente(db, cliente).enviar("loop")
    assert "límite" in r.texto
    assert len(cliente.requests) == 3
