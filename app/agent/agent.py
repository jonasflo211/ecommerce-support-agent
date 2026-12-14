"""Agent loop with tool calling, independent of the model provider (Claude or Ollama).

A manual loop because we need to pause before actions that require human confirmation and record
every action in the audit log.

Usage:
    agent = Agent(db)           # provider from AGENT_PROVIDER in .env
    r = agent.send("Cancela el pedido 12, el cliente se arrepintió")
    if r.pending:               # the loop is paused waiting for a human
        r = agent.resolve({p.tool_use_id: True for p in r.pending})
    print(r.text)
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.agent import executor
from app.agent.prompt import SYSTEM_PROMPT
from app.agent.providers import (
    Message,
    Provider,
    ToolCall,
    ToolCallResult,
    ToolResultsMessage,
    UserMessage,
    create_provider,
)
from app.agent.tools import TOOLS_BY_NAME, definitions
from app.db.models import ActionLog

# Cap on model calls per instruction: avoids endless loops if something goes wrong.
MAX_ITERATIONS = 15
# Max length of the result stored in action_log (lookups can return long lists).
MAX_LOGGED_RESULT = 2000

ActionStatus = Literal["executed", "failed", "rejected"]

# Messages for the operator, who works in Spanish (the agent replies in Spanish too).
REFUSAL_TEXT = "El modelo no pudo procesar esta solicitud."
MAX_TOKENS_TEXT = "La respuesta se cortó por longitud. Intenta una instrucción más acotada."
MAX_ITERATIONS_TEXT = "Se alcanzó el límite de pasos para esta instrucción; revisa el estado y vuelve a intentarlo."


@dataclass(frozen=True)
class PendingAction:
    """A tool call waiting for human approval before it runs."""

    tool_use_id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class PerformedAction:
    """What really happened with a tool call, according to the system (not to the model's text)."""

    name: str
    input: dict[str, Any]
    status: ActionStatus
    required_confirmation: bool
    modifies: bool
    detail: str | None = None


@dataclass
class AgentResponse:
    text: str
    pending: list[PendingAction] = field(default_factory=list)
    # Every tool call since the operator gave the instruction (including the ones before confirming).
    actions: list[PerformedAction] = field(default_factory=list)

    @property
    def awaiting_confirmation(self) -> bool:
        return bool(self.pending)


class Agent:
    def __init__(self, db: Session, provider: Provider | None = None) -> None:
        self.db = db
        self.provider = provider or create_provider()
        self.history: list[Message] = []
        self._tools = definitions()
        # While actions are pending: results already done in the same turn and the actions on hold.
        self._partial_results: list[ToolCallResult] = []
        self._pending: list[PendingAction] = []
        self._instruction: str | None = None
        self._actions: list[PerformedAction] = []

    # ------------------------------------------------------------ public API

    def send(self, text: str) -> AgentResponse:
        """Send an operator instruction and run the loop until a final answer or a pending confirmation."""
        self._actions = []
        if self._pending:
            # The operator typed instead of confirming: the pending actions count as not approved.
            results = self._close_pending(
                {p.tool_use_id: False for p in self._pending},
                reason="The operator did not confirm it and sent a new instruction.",
            )
            self.history.append(ToolResultsMessage(results, text=text))
        else:
            self.history.append(UserMessage(text))
        self._instruction = text
        return self._loop()

    def resolve(self, decisions: dict[str, bool]) -> AgentResponse:
        """Apply the operator's decision (tool_use_id -> approved) to the pending actions and continue."""
        if not self._pending:
            raise RuntimeError("There are no actions pending confirmation")
        missing = {p.tool_use_id for p in self._pending} - decisions.keys()
        if missing:
            raise ValueError(f"Missing a decision for: {', '.join(sorted(missing))}")
        self.history.append(ToolResultsMessage(self._close_pending(decisions)))
        return self._loop()

    # ------------------------------------------------------------ loop

    def _loop(self) -> AgentResponse:
        response = self._run_loop()
        response.actions = list(self._actions)
        return response

    def _run_loop(self) -> AgentResponse:
        for _ in range(MAX_ITERATIONS):
            model_response = self.provider.generate(SYSTEM_PROMPT, self.history, self._tools)
            message = model_response.message

            # These turns are not stored: they may carry a truncated tool call with no result, and the
            # next message would be invalid. A truncated call can look valid: it is never executed.
            if model_response.stop_reason == "refusal":
                return AgentResponse(message.text or REFUSAL_TEXT)
            if model_response.stop_reason == "max_tokens":
                return AgentResponse(message.text or MAX_TOKENS_TEXT)

            self.history.append(message)
            if not message.tool_calls:
                return AgentResponse(message.text)

            ready, pending = self._process_calls(message.tool_calls)
            if pending:
                self._partial_results, self._pending = ready, pending
                return AgentResponse(message.text, pending)
            # All of the turn's results go together in a single message.
            self.history.append(ToolResultsMessage(ready))

        return AgentResponse(MAX_ITERATIONS_TEXT)

    def _process_calls(self, calls: list[ToolCall]) -> tuple[list[ToolCallResult], list[PendingAction]]:
        """Run the calls that need no confirmation; set aside the ones that do."""
        ready: list[ToolCallResult] = []
        pending: list[PendingAction] = []
        for call in calls:
            if executor.requires_confirmation(call.name, call.input):
                pending.append(PendingAction(call.id, call.name, call.input))
            else:
                result = executor.execute(self.db, call.name, call.input)
                self._record(call.name, call.input, result, required_confirmation=False)
                ready.append(_call_result(call.id, call.name, result))
        return ready, pending

    def _close_pending(self, decisions: dict[str, bool],
                       reason: str = "The operator rejected the action.") -> list[ToolCallResult]:
        results = list(self._partial_results)
        for p in self._pending:
            if decisions.get(p.tool_use_id):
                result = executor.execute(self.db, p.name, p.input, confirmed=True)
                self._record(p.name, p.input, result, required_confirmation=True)
                results.append(_call_result(p.tool_use_id, p.name, result))
            else:
                self._record(p.name, p.input, None, required_confirmation=True, detail=reason)
                results.append(ToolCallResult(p.tool_use_id, p.name, is_error=True, content=(
                    f"ACTION NOT EXECUTED: {p.name} was not performed. {reason} Nothing changed in the database. "
                    "Tell the operator the action was not done and do not repeat it without asking."
                )))
        self._partial_results, self._pending = [], []
        return results

    def _record(self, name: str, tool_input: dict[str, Any], result: executor.ToolResult | None, *,
                required_confirmation: bool, detail: str | None = None) -> None:
        """Store the call in action_log and in the response's list of actions.

        result=None means the operator rejected it and it did not run.
        """
        if result is None:
            status: ActionStatus = "rejected"
            text = f"Rejected: {detail}"
        elif result.ok:
            status, text = "executed", result.to_content()[:MAX_LOGGED_RESULT]
        else:
            status, text = "failed", result.error or "Error"
            detail = result.error
        tool = TOOLS_BY_NAME.get(name)
        ticket_id, order_id = _related_ids(name, tool_input, result.data if result and result.ok else None)

        self.db.add(ActionLog(
            action=name, ticket_id=ticket_id, order_id=order_id, parameters=tool_input, result=text,
            success=status == "executed", required_confirmation=required_confirmation,
            original_instruction=self._instruction,
        ))
        self.db.commit()
        self._actions.append(PerformedAction(name, tool_input, status, required_confirmation,
                                             modifies=tool.modifies if tool else False, detail=detail))


def _related_ids(name: str, tool_input: dict[str, Any], data: Any) -> tuple[int | None, int | None]:
    """The action's ticket_id and order_id, so the log can be filtered by case."""

    def integer(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    ticket_id, order_id = integer(tool_input.get("ticket_id")), integer(tool_input.get("order_id"))
    if isinstance(data, dict):
        ticket_id = ticket_id or integer(data.get("ticket_id"))
        order_id = order_id or integer(data.get("order_id"))
        if name == "create_ticket":
            ticket_id = integer(data.get("id"))
    return ticket_id, order_id


def _call_result(id_: str, name: str, result: executor.ToolResult) -> ToolCallResult:
    return ToolCallResult(id_, name, result.to_content(), is_error=not result.ok)
