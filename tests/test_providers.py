"""Ollama provider and provider selection, with a fake Ollama client (no server)."""

import copy
from types import SimpleNamespace
from typing import Any, cast

import httpx
import ollama
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agent import Agent
from app.agent.providers import ProviderError, create_provider
from app.agent.providers.claude import ClaudeProvider
from app.agent.providers.ollama import OllamaProvider
from app.db.models import Order, OrderItem, OrderStatus, Product
from scripts.seed import seed


def call(name: str, arguments: Any) -> SimpleNamespace:
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def response(text: str = "", *calls: SimpleNamespace, done_reason: str = "stop") -> SimpleNamespace:
    return SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=list(calls) or None),
                           done_reason=done_reason)


class FakeOllama:
    def __init__(self, *responses: SimpleNamespace | Exception) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def chat(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(copy.deepcopy(kwargs))
        r = self._responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _agent(db: Session, client: FakeOllama) -> Agent:
    return Agent(db, OllamaProvider(client=cast(ollama.Client, client)))


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


# ---------------------------------------------------------------- Ollama API format


def test_request_in_ollama_format(db: Session) -> None:
    client = FakeOllama(response("Hola"))
    assert _agent(db, client).send("hola").text == "Hola"

    req = client.requests[0]
    assert req["model"] == "qwen2.5:3b"
    assert req["messages"][0]["role"] == "system"
    assert req["messages"][1] == {"role": "user", "content": "hola"}
    assert req["options"]["num_ctx"] >= 8192  # Ollama's default context is not enough
    tool = req["tools"][0]
    assert tool["type"] == "function"
    assert set(tool["function"]) == {"name", "description", "parameters"}


def test_tool_call_and_result_in_ollama_format(db: Session) -> None:
    client = FakeOllama(
        response("", call("get_order", {"order_id": 1})),
        response("El pedido 1 va bien."),
    )
    r = _agent(db, client).send("¿cómo va el pedido 1?")
    assert r.text == "El pedido 1 va bien."

    messages = client.requests[1]["messages"]
    assistant, result = messages[-2], messages[-1]
    assert assistant["tool_calls"] == [{"function": {"name": "get_order", "arguments": {"order_id": 1}}}]
    assert result["role"] == "tool"
    assert result["tool_name"] == "get_order"
    assert '"id": 1' in result["content"]


def test_arguments_as_json_text(db: Session) -> None:
    client = FakeOllama(
        response("", call("get_ticket", '{"ticket_id": 1}')),
        response("ok"),
    )
    _agent(db, client).send("ticket 1")
    assert '"error"' not in client.requests[1]["messages"][-1]["content"]


def test_confirmation_works_the_same_with_ollama(db: Session) -> None:
    product = db.scalars(select(Product).where(Product.stock >= 1)).first()
    assert product is not None
    order = Order(customer_id=1, status=OrderStatus.PAID, total=product.price, shipping_address="Calle 1")
    order.items.append(OrderItem(product_id=product.id, quantity=1, unit_price=product.price))
    db.add(order)
    db.commit()

    client = FakeOllama(
        response("", call("cancel_order", {"order_id": order.id, "reason": "x"})),
        response("Cancelado."),
    )
    agent = _agent(db, client)
    r = agent.send("cancela")
    assert r.awaiting_confirmation
    db.refresh(order)
    assert order.status == OrderStatus.PAID

    agent.resolve({r.pending[0].tool_use_id: True})
    db.refresh(order)
    assert order.status == OrderStatus.CANCELLED


def test_truncated_response_runs_nothing(db: Session) -> None:
    client = FakeOllama(response("", call("get_ticket", {"ticket_id": 1}), done_reason="length"))
    r = _agent(db, client).send("x")
    assert "cortó" in r.text


# ---------------------------------------------------------------- clear errors


@pytest.mark.parametrize(("error", "fragment"), [
    (httpx.ConnectError("refused"), "ollama serve"),
    (ollama.ResponseError("model not found", 404), "ollama pull"),
    (httpx.ReadTimeout("slow"), "did not respond"),
])
def test_ollama_errors_are_readable(db: Session, error: Exception, fragment: str) -> None:
    with pytest.raises(ProviderError, match=fragment):
        _agent(db, FakeOllama(error)).send("hola")


# ---------------------------------------------------------------- selection through .env


def test_create_provider_from_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    assert isinstance(create_provider(), OllamaProvider)  # free by default

    monkeypatch.setenv("AGENT_PROVIDER", "claude")
    provider = create_provider()
    assert isinstance(provider, ClaudeProvider)
    assert provider.model == "claude-opus-5-5"

    monkeypatch.setenv("AGENT_PROVIDER", "ollama")
    monkeypatch.setenv("AGENT_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.50:11434")
    provider = create_provider()
    assert (provider.model, cast(OllamaProvider, provider).host) == ("qwen2.5:7b", "http://192.168.1.50:11434")

    monkeypatch.setenv("AGENT_PROVIDER", "other")
    with pytest.raises(ValueError):
        create_provider()
