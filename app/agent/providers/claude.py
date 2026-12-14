"""Claude provider (Anthropic API, paid)."""

import os
from collections.abc import Sequence
from typing import Any

import anthropic

from app.agent.providers import (
    AssistantMessage,
    Message,
    ModelResponse,
    ProviderError,
    StopReason,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)

DEFAULT_MODEL = "claude-opus-5-5"
MAX_TOKENS = 16000
# If the model declines the request because of its safety filters, the API retries it on another model.
BETAS: list[Any] = ["server-side-fallback-2026-07-01"]
NO_CREDENTIALS = "No Claude API credentials: run `ant auth login` or set ANTHROPIC_API_KEY in .env"


class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str | None = None, client: anthropic.Anthropic | None = None,
                 effort: str | None = None) -> None:
        self.model = model or DEFAULT_MODEL
        # Money is involved: "high" instead of Opus 5.5's default "medium".
        self.effort = effort or os.getenv("AGENT_EFFORT", "high")
        self._client = client

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def generate(self, system: str, history: Sequence[Message], tools: list[dict[str, Any]]) -> ModelResponse:
        try:
            r = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=tools,  # type: ignore[arg-type]  # the neutral format is Claude's
                messages=[_to_message(m) for m in history],  # type: ignore[misc]
                output_config={"effort": self.effort},  # type: ignore[typeddict-item]
                cache_control={"type": "ephemeral"},  # caches tools + system + history across iterations
                betas=BETAS,
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise ProviderError(NO_CREDENTIALS) from exc
        except TypeError as exc:
            # The SDK raises TypeError (not AuthenticationError) when it finds no credentials at all.
            if "authentication" not in str(exc):
                raise
            raise ProviderError(NO_CREDENTIALS) from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Claude API rate limit reached; wait a moment.") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Cannot connect to the Claude API.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Claude API error ({exc.status_code}): {exc.message}") from exc

        calls = [ToolCall(b.id, b.name, dict(b.input) if isinstance(b.input, dict) else {})
                 for b in r.content if b.type == "tool_use"]
        text = "\n".join(b.text for b in r.content if b.type == "text").strip()
        message = AssistantMessage(text=text, tool_calls=calls, raw=r.content)
        return ModelResponse(message, _stop_reason(r.stop_reason, bool(calls)))


def _stop_reason(stop_reason: str | None, has_calls: bool) -> StopReason:
    if stop_reason == "max_tokens":
        return "max_tokens"
    if stop_reason == "refusal":
        return "refusal"
    return "tool_use" if has_calls else "end"


def _to_message(m: Message) -> dict[str, Any]:
    if isinstance(m, UserMessage):
        return {"role": "user", "content": m.text}
    if isinstance(m, AssistantMessage):
        # The original content, untouched: this keeps the thinking blocks.
        return {"role": "assistant", "content": m.raw if m.raw is not None else m.text}
    blocks: list[dict[str, Any]] = []
    for r in m.results:
        block: dict[str, Any] = {"type": "tool_result", "tool_use_id": r.id, "content": r.content}
        if r.is_error:
            block["is_error"] = True
        blocks.append(block)
    if m.text:
        blocks.append({"type": "text", "text": m.text})
    return {"role": "user", "content": blocks}
