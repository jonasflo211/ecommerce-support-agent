"""Proveedor Ollama y selección de proveedor, con un cliente de Ollama falso (sin servidor)."""

import copy
from types import SimpleNamespace
from typing import Any, cast

import httpx
import ollama
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agente import Agente
from app.agent.proveedores import ErrorProveedor, crear_proveedor
from app.agent.proveedores.claude import ProveedorClaude
from app.agent.proveedores.ollama import ProveedorOllama
from app.db.models import EstadoPedido, ItemPedido, Pedido, Producto
from scripts.seed import seed


def llamada(nombre: str, argumentos: Any) -> SimpleNamespace:
    return SimpleNamespace(function=SimpleNamespace(name=nombre, arguments=argumentos))


def respuesta(texto: str = "", *llamadas: SimpleNamespace, done_reason: str = "stop") -> SimpleNamespace:
    return SimpleNamespace(message=SimpleNamespace(content=texto, tool_calls=list(llamadas) or None),
                           done_reason=done_reason)


class OllamaFalso:
    def __init__(self, *respuestas: SimpleNamespace | Exception) -> None:
        self._respuestas = list(respuestas)
        self.requests: list[dict[str, Any]] = []

    def chat(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(copy.deepcopy(kwargs))
        r = self._respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _agente(db: Session, cliente: OllamaFalso) -> Agente:
    return Agente(db, ProveedorOllama(cliente=cast(ollama.Client, cliente)))


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


# ---------------------------------------------------------------- formato de la API de Ollama


def test_request_en_formato_ollama(db: Session) -> None:
    cliente = OllamaFalso(respuesta("Hola"))
    assert _agente(db, cliente).enviar("hola").texto == "Hola"

    req = cliente.requests[0]
    assert req["model"] == "qwen2.5:3b"
    assert req["messages"][0]["role"] == "system"
    assert req["messages"][1] == {"role": "user", "content": "hola"}
    assert req["options"]["num_ctx"] >= 8192  # el contexto por defecto de Ollama no alcanza
    tool = req["tools"][0]
    assert tool["type"] == "function"
    assert set(tool["function"]) == {"name", "description", "parameters"}


def test_tool_y_resultado_en_formato_ollama(db: Session) -> None:
    cliente = OllamaFalso(
        respuesta("", llamada("consultar_pedido", {"pedido_id": 1})),
        respuesta("El pedido 1 va bien."),
    )
    r = _agente(db, cliente).enviar("¿cómo va el pedido 1?")
    assert r.texto == "El pedido 1 va bien."

    mensajes = cliente.requests[1]["messages"]
    asistente, resultado = mensajes[-2], mensajes[-1]
    assert asistente["tool_calls"] == [{"function": {"name": "consultar_pedido", "arguments": {"pedido_id": 1}}}]
    assert resultado["role"] == "tool"
    assert resultado["tool_name"] == "consultar_pedido"
    assert '"id": 1' in resultado["content"]


def test_argumentos_como_texto_json(db: Session) -> None:
    cliente = OllamaFalso(
        respuesta("", llamada("consultar_ticket", '{"ticket_id": 1}')),
        respuesta("ok"),
    )
    _agente(db, cliente).enviar("ticket 1")
    assert '"error"' not in cliente.requests[1]["messages"][-1]["content"]


def test_confirmacion_funciona_igual_con_ollama(db: Session) -> None:
    producto = db.scalars(select(Producto).where(Producto.stock >= 1)).first()
    assert producto is not None
    pedido = Pedido(cliente_id=1, estado=EstadoPedido.PAGADO, total=producto.precio, direccion_envio="Calle 1")
    pedido.items.append(ItemPedido(producto_id=producto.id, cantidad=1, precio_unitario=producto.precio))
    db.add(pedido)
    db.commit()

    cliente = OllamaFalso(
        respuesta("", llamada("cancelar_pedido", {"pedido_id": pedido.id, "motivo": "x"})),
        respuesta("Cancelado."),
    )
    agente = _agente(db, cliente)
    r = agente.enviar("cancela")
    assert r.esperando_confirmacion
    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.PAGADO

    agente.resolver({r.pendientes[0].tool_use_id: True})
    db.refresh(pedido)
    assert pedido.estado == EstadoPedido.CANCELADO


def test_respuesta_cortada_no_ejecuta(db: Session) -> None:
    cliente = OllamaFalso(respuesta("", llamada("consultar_ticket", {"ticket_id": 1}), done_reason="length"))
    r = _agente(db, cliente).enviar("x")
    assert "cortó" in r.texto


# ---------------------------------------------------------------- errores claros


@pytest.mark.parametrize(("error", "fragmento"), [
    (httpx.ConnectError("refused"), "ollama serve"),
    (ollama.ResponseError("model not found", 404), "ollama pull"),
    (httpx.ReadTimeout("lento"), "no respondió"),
])
def test_errores_de_ollama_son_legibles(db: Session, error: Exception, fragmento: str) -> None:
    with pytest.raises(ErrorProveedor, match=fragmento):
        _agente(db, OllamaFalso(error)).enviar("hola")


# ---------------------------------------------------------------- selección por .env


def test_crear_proveedor_por_variable_de_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTE_PROVEEDOR", raising=False)
    monkeypatch.delenv("AGENTE_MODELO", raising=False)
    assert isinstance(crear_proveedor(), ProveedorOllama)  # gratis por defecto

    monkeypatch.setenv("AGENTE_PROVEEDOR", "claude")
    proveedor = crear_proveedor()
    assert isinstance(proveedor, ProveedorClaude)
    assert proveedor.modelo == "claude-opus-5-5"

    monkeypatch.setenv("AGENTE_PROVEEDOR", "ollama")
    monkeypatch.setenv("AGENTE_MODELO", "qwen2.5:7b")
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.50:11434")
    proveedor = crear_proveedor()
    assert (proveedor.modelo, cast(ProveedorOllama, proveedor).host) == ("qwen2.5:7b", "http://192.168.1.50:11434")

    monkeypatch.setenv("AGENTE_PROVEEDOR", "otro")
    with pytest.raises(ValueError):
        crear_proveedor()
