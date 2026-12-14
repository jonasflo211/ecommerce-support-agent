"""Run a tool the model asked for: validate the input, enforce the confirmation gate and catch errors.

It never raises to the agent loop: every error comes back as a ToolResult so the model can read it and
decide what to do (fix the parameters, ask the operator, etc.).
"""

import json
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.tools import TOOLS_BY_NAME
from app.services import ServiceError


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    data: Any = None
    error: str | None = None
    # True when the action did not run because human confirmation is missing.
    pending_confirmation: bool = False

    def to_content(self) -> str:
        """Text for the tool result block sent back to the model."""
        if self.pending_confirmation:
            return json.dumps({"status": "pending_confirmation", "message": self.error}, ensure_ascii=False)
        if not self.ok:
            return json.dumps({"error": self.error}, ensure_ascii=False)
        return json.dumps(self.data, ensure_ascii=False)


def _readable_errors(exc: ValidationError) -> str:
    parts = [f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}" for e in exc.errors()]
    return "Invalid parameters. " + "; ".join(parts)


def requires_confirmation(name: str, tool_input: dict[str, Any]) -> bool:
    """True if the tool exists, its input is valid and the action needs human confirmation.

    With invalid input it returns False: execute() will reject it without touching anything and the model will see the error.
    """
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return False
    try:
        return tool.requires_confirmation(tool.input_model.model_validate(tool_input))
    except ValidationError:
        return False


def execute(db: Session, name: str, tool_input: dict[str, Any], *, confirmed: bool = False) -> ToolResult:
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return ToolResult(ok=False, error=f"The tool {name!r} does not exist")

    try:
        data = tool.input_model.model_validate(tool_input)
    except ValidationError as exc:
        return ToolResult(ok=False, error=_readable_errors(exc))

    if tool.requires_confirmation(data) and not confirmed:
        return ToolResult(
            ok=False,
            pending_confirmation=True,
            error=f"The action {name} requires human confirmation. It was not executed: describe to the "
                  "operator exactly what you are going to do and ask them to confirm.",
        )

    try:
        return ToolResult(ok=True, data=tool.handler(db, data))
    except ServiceError as exc:
        db.rollback()  # leave the session clean if the failure happened halfway through a write
        return ToolResult(ok=False, error=exc.message)
