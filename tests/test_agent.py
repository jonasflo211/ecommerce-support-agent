"""Agent loop with the Claude provider and a fake HTTP client: scripted responses, no network or tokens.

Checks both the loop (confirmations, errors) and that the messages go out in the Claude API format.
"""

import copy
import json
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import agent as agent_module
from app.agent.agent import Agent
from app.agent.providers import UserMessage
from app.agent.providers.claude import ClaudeProvider
from app.db.models import Order, OrderItem, OrderStatus, Product, Ticket
from scripts.seed import seed


def text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def tool(id_: str, name: str, **tool_input: Any) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=tool_input)


def response(*blocks: SimpleNamespace, stop: str | None = None) -> SimpleNamespace:
    uses_tools = any(b.type == "tool_use" for b in blocks)
    return SimpleNamespace(content=list(blocks), stop_reason=stop or ("tool_use" if uses_tools else "end_turn"))


class FakeClient:
    """Imitates client.beta.messages.create: returns the responses in order and stores every request."""

    def __init__(self, *responses: SimpleNamespace) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(copy.deepcopy(kwargs))
        return self._responses.pop(0)

    def tool_results(self, n_request: int) -> list[dict[str, Any]]:
        """tool_result blocks of the last user message sent in request n."""
        content = self.requests[n_request]["messages"][-1]["content"]
        return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]


def _agent(db: Session, client: FakeClient) -> Agent:
    """Agent with the real Claude provider, but with the fake HTTP client."""
    return Agent(db, ClaudeProvider(client=cast(anthropic.Anthropic, client)))


@pytest.fixture
def db(session: Session) -> Session:
    seed(session)
    return session


def _paid_order(db: Session) -> Order:
    product = db.scalars(select(Product).where(Product.stock >= 1)).first()
    assert product is not None
    order = Order(customer_id=1, status=OrderStatus.PAID, total=product.price, shipping_address="Calle 1")
    order.items.append(OrderItem(product_id=product.id, quantity=1, unit_price=product.price))
    db.add(order)
    db.commit()
    return order


# ---------------------------------------------------------------- API request


def test_request_has_model_tools_and_cache(db: Session) -> None:
    client = FakeClient(response(text("Hola")))
    r = _agent(db, client).send("hola")
    assert r.text == "Hola"
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["cache_control"] == {"type": "ephemeral"}
    assert req["fallbacks"] == "default"
    assert {t["name"] for t in req["tools"]} >= {"get_order", "cancel_order"}
    assert "thinking" not in req  # on Opus 5.5 reasoning is always on; it is controlled with effort


# ---------------------------------------------------------------- loop with tools


def test_lookup_and_final_answer(db: Session) -> None:
    order = db.scalars(select(Order)).first()
    assert order is not None
    client = FakeClient(
        response(text("Lo reviso."), tool("t1", "get_order", order_id=order.id)),
        response(text(f"El pedido {order.id} está {order.status}.")),
    )
    r = _agent(db, client).send(f"¿cómo va el pedido {order.id}?")

    assert not r.awaiting_confirmation
    assert str(order.status) in r.text
    [result] = client.tool_results(1)
    assert result["tool_use_id"] == "t1"
    assert json.loads(result["content"])["id"] == order.id


def test_parallel_calls_come_back_in_one_message(db: Session) -> None:
    client = FakeClient(
        response(tool("a", "get_order", order_id=1), tool("b", "get_ticket", ticket_id=1)),
        response(text("Listo")),
    )
    _agent(db, client).send("revisa el pedido 1 y el ticket 1")
    assert [r["tool_use_id"] for r in client.tool_results(1)] == ["a", "b"]


def test_tool_error_comes_back_as_is_error(db: Session) -> None:
    client = FakeClient(
        response(tool("t1", "get_order", order_id=99999)),
        response(text("Ese pedido no existe.")),
    )
    _agent(db, client).send("pedido 99999")
    [result] = client.tool_results(1)
    assert result["is_error"] is True
    assert "does not exist" in result["content"]


# ---------------------------------------------------------------- human confirmation


def test_destructive_action_pauses_the_loop_without_running(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(response(text("Voy a cancelarlo."),
                                 tool("c1", "cancel_order", order_id=order.id, reason="arrepentido")))
    r = _agent(db, client).send(f"cancela el pedido {order.id}")

    assert r.awaiting_confirmation
    assert [(p.tool_use_id, p.name) for p in r.pending] == [("c1", "cancel_order")]
    db.refresh(order)
    assert order.status == OrderStatus.PAID
    assert len(client.requests) == 1  # it didn't keep calling the model


def test_confirmed_action_runs_and_the_loop_continues(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(
        response(tool("c1", "cancel_order", order_id=order.id, reason="arrepentido")),
        response(text("Pedido cancelado.")),
    )
    agent = _agent(db, client)
    agent.send(f"cancela el pedido {order.id}")
    r = agent.resolve({"c1": True})

    assert r.text == "Pedido cancelado."
    db.refresh(order)
    assert order.status == OrderStatus.CANCELLED
    [result] = client.tool_results(1)
    assert "is_error" not in result


def test_rejected_action_does_not_run_and_the_model_knows(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(
        response(tool("c1", "cancel_order", order_id=order.id, reason="arrepentido")),
        response(text("Entendido, no lo cancelo.")),
    )
    agent = _agent(db, client)
    agent.send(f"cancela el pedido {order.id}")
    agent.resolve({"c1": False})

    db.refresh(order)
    assert order.status == OrderStatus.PAID
    [result] = client.tool_results(1)
    assert result["is_error"] is True
    assert "rejected" in result["content"]


def test_lookup_and_pending_action_in_the_same_turn(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(
        response(tool("l1", "get_order", order_id=order.id),
                 tool("c1", "cancel_order", order_id=order.id, reason="x")),
        response(text("Hecho.")),
    )
    agent = _agent(db, client)
    r = agent.send("consulta y cancela")
    assert [p.tool_use_id for p in r.pending] == ["c1"]

    agent.resolve({"c1": True})
    # The lookup already done and the confirmed action travel together, in the order of the calls.
    assert [b["tool_use_id"] for b in client.tool_results(1)] == ["l1", "c1"]


def test_new_instruction_with_pending_actions_counts_them_as_not_approved(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(
        response(tool("c1", "cancel_order", order_id=order.id, reason="x")),
        response(text("Ok, no cancelo; reviso el ticket.")),
    )
    agent = _agent(db, client)
    agent.send("cancela")
    agent.send("mejor no, revisa el ticket 1")

    db.refresh(order)
    assert order.status == OrderStatus.PAID
    last = client.requests[1]["messages"][-1]["content"]
    assert last[0]["type"] == "tool_result" and last[0]["is_error"] is True
    assert last[-1] == {"type": "text", "text": "mejor no, revisa el ticket 1"}


def test_resolve_requires_a_decision_for_every_pending_action(db: Session) -> None:
    order = _paid_order(db)
    ticket = db.scalars(select(Ticket)).first()
    assert ticket is not None
    client = FakeClient(response(
        tool("c1", "cancel_order", order_id=order.id, reason="x"),
        tool("c2", "close_ticket", ticket_id=ticket.id, resolution="x"),
    ))
    agent = _agent(db, client)
    agent.send("cancela y cierra")
    with pytest.raises(ValueError, match="c2"):
        agent.resolve({"c1": True})
    with pytest.raises(RuntimeError):
        _agent(db, FakeClient()).resolve({})


def test_small_refund_asks_no_confirmation(db: Session) -> None:
    order = db.scalars(select(Order)).first()
    assert order is not None
    client = FakeClient(
        response(tool("r1", "request_refund", order_id=order.id, amount="1000.00", reason="x")),
        response(text("Listo")),
    )
    r = _agent(db, client).send("reembolsa 1000")
    # It asked for no confirmation (even if the deadline rule rejects it: that goes back to the model as an error).
    assert not r.awaiting_confirmation


# ---------------------------------------------------------------- unusual outputs


def test_max_tokens_runs_no_tools_and_keeps_the_history_valid(db: Session) -> None:
    order = _paid_order(db)
    client = FakeClient(
        response(tool("c1", "cancel_order", order_id=order.id, reason="x"), stop="max_tokens"),
        response(text("ok")),
    )
    agent = _agent(db, client)
    r = agent.send("cancela")
    assert not r.awaiting_confirmation
    assert "cortó" in r.text
    # The truncated turn didn't stay in the history: there is no orphan tool_use.
    assert all(isinstance(m, UserMessage) for m in agent.history)
    agent.send("sigue")
    assert client.requests[1]["messages"][-1]["content"] == "sigue"


def test_refusal(db: Session) -> None:
    client = FakeClient(response(stop="refusal"))
    r = _agent(db, client).send("algo")
    assert "no pudo" in r.text


def test_iteration_limit(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_module, "MAX_ITERATIONS", 3)
    client = FakeClient(*[response(tool(f"t{i}", "get_ticket", ticket_id=1)) for i in range(3)])
    r = _agent(db, client).send("loop")
    assert "límite" in r.text
    assert len(client.requests) == 3
