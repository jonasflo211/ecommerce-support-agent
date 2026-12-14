"""Model providers for the agent: Claude (paid API) or Ollama (local, free).

The agent loop works with these neutral types; each provider translates them to its API's format.
Chosen with AGENT_PROVIDER in .env ("ollama" by default).
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolCallResult:
    id: str
    name: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class UserMessage:
    text: str


@dataclass(frozen=True)
class AssistantMessage:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    # The provider's original response. Claude needs it intact (thinking blocks) in the history.
    raw: Any = None


@dataclass(frozen=True)
class ToolResultsMessage:
    """One turn's tool results, optionally followed by new text from the operator."""

    results: list[ToolCallResult]
    text: str | None = None


Message = UserMessage | AssistantMessage | ToolResultsMessage

# end: final answer · tool_use: asks to run tools · max_tokens: cut off · refusal: the model declined
StopReason = Literal["end", "tool_use", "max_tokens", "refusal"]


@dataclass(frozen=True)
class ModelResponse:
    message: AssistantMessage
    stop_reason: StopReason


class ProviderError(Exception):
    """Failure talking to the model (no credentials, server down, model not downloaded...)."""


class Provider(Protocol):
    name: str
    model: str

    def generate(self, system: str, history: Sequence[Message], tools: list[dict[str, Any]]) -> ModelResponse:
        """Ask for the next response. `tools` uses the neutral format: name, description, input_schema."""
        ...


def create_provider() -> Provider:
    """Provider chosen by AGENT_PROVIDER (ollama | claude) and AGENT_MODEL."""
    name = os.getenv("AGENT_PROVIDER", "ollama").strip().lower()
    model = os.getenv("AGENT_MODEL") or None
    if name == "ollama":
        from app.agent.providers.ollama import OllamaProvider

        return OllamaProvider(model=model)
    if name == "claude":
        from app.agent.providers.claude import ClaudeProvider

        return ClaudeProvider(model=model)
    raise ValueError(f"Unknown AGENT_PROVIDER: {name!r} (use 'ollama' or 'claude')")
