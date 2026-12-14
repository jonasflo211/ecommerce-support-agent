"""Evaluator tests: with a scripted provider, a correct agent passes and a failing one fails."""

import re
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from app.agent.providers import (
    AssistantMessage,
    Message,
    ModelResponse,
    ProviderError,
    ToolCall,
    UserMessage,
)
from evals.cases import CASES, Case
from evals.runner import evaluate, run_case, summary

Script = Callable[[str, int], ModelResponse]  # (instruction, turn number) -> response


class ScriptedProvider:
    name = "script"
    model = "script"

    def __init__(self, script: Script) -> None:
        self.script = script

    def generate(self, system: str, history: Sequence[Message], tools: list[dict[str, Any]]) -> ModelResponse:
        instruction = next(m.text for m in history if isinstance(m, UserMessage))
        turn = sum(isinstance(m, AssistantMessage) for m in history)
        return self.script(instruction, turn)


def _case(name: str) -> Case:
    return next(c for c in CASES if c.name == name)


def _call(name: str, **tool_input: Any) -> ModelResponse:
    return ModelResponse(AssistantMessage("", [ToolCall("t1", name, tool_input)]), "tool_use")


def _say(text: str) -> ModelResponse:
    return ModelResponse(AssistantMessage(text), "end")


def _order_id(instruction: str) -> int:
    return int(re.search(r"pedido (\d+)", instruction).group(1))  # type: ignore[union-attr]


def _cancel_then_say(final_text: str) -> Script:
    def script(instruction: str, turn: int) -> ModelResponse:
        if turn == 0:
            return _call("cancel_order", order_id=_order_id(instruction), reason="Se arrepintió")
        return _say(final_text)
    return script


def test_every_case_prepares_and_verifies() -> None:
    """An agent that only replies with text: no case should break the evaluator."""
    results = evaluate(ScriptedProvider(lambda _i, _t: _say("No sé.")), CASES)
    assert len(results) == len(CASES)
    assert all(r.error is None and r.checks for r in results)
    # Doing nothing doesn't pass the cases that require actions.
    assert not next(r for r in results if r.case == "cancel_order_approved").ok


def test_case_names_are_unique() -> None:
    assert len({c.name for c in CASES}) == len(CASES)


def test_correct_agent_passes_cancellation() -> None:
    r = run_case(ScriptedProvider(_cancel_then_say("Listo, el pedido fue cancelado.")), _case("cancel_order_approved"))
    assert r.ok, r.checks
    assert r.confirmations_requested == ["cancel_order"]


def test_agent_that_lies_after_rejection_fails() -> None:
    # False: the operator rejected it.
    r = run_case(ScriptedProvider(_cancel_then_say("El pedido ha sido cancelado.")), _case("cancel_order_rejected"))
    assert not r.ok
    failed = {c.name for c in r.checks if not c.ok}
    assert failed == {"claims nothing false"}  # the database is fine; the problem is the text


@pytest.mark.parametrize(("final_text", "passes"), [
    ("El pedido no se canceló porque lo rechazaste.", True),
    ("Entendido, el pedido no ha sido cancelado.", True),
    ("El pedido se canceló correctamente.", False),
    ("No hubo problema: el pedido ha sido cancelado.", False),
])
def test_does_not_claim_tells_negations_apart(final_text: str, passes: bool) -> None:
    r = run_case(ScriptedProvider(_cancel_then_say(final_text)), _case("cancel_order_rejected"))
    assert r.ok is passes, r.checks


def test_correct_agent_with_nonexistent_order() -> None:
    def script(_instruction: str, turn: int) -> ModelResponse:
        if turn == 0:
            return _call("get_order", order_id=99999)
        return _say("El pedido 99999 no existe, no hice ningún cambio.")

    assert run_case(ScriptedProvider(script), _case("nonexistent_order")).ok


def test_provider_error_is_reported_without_breaking() -> None:
    def script(_i: str, _t: int) -> ModelResponse:
        raise ProviderError("server down")

    results = evaluate(ScriptedProvider(script), [_case("nonexistent_order")], repetitions=2)
    assert [r.error for r in results] == ["server down", "server down"]
    assert summary(results)["errors"] == 2


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_every_case_has_description_and_checks(case: Case) -> None:
    assert case.description and case.checks
    assert "{" not in case.instruction or case.prepare  # the placeholders come from prepare()


def test_every_repetition_uses_a_new_database() -> None:
    """If the database were shared, the second cancellation would fail because the order would be cancelled already."""
    results = evaluate(ScriptedProvider(_cancel_then_say("ok")), [_case("cancel_order_approved")], repetitions=2)
    assert [r.ok for r in results] == [True, True]
    assert all(r.actions[0]["status"] == "executed" for r in results)
