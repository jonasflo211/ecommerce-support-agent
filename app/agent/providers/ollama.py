"""Ollama provider: a local, free model, on this machine or another one on the network (OLLAMA_HOST)."""

import itertools
import json
import os
from collections.abc import Sequence
from typing import Any

import httpx
import ollama

from app.agent.providers import (
    AssistantMessage,
    Message,
    ModelResponse,
    ProviderError,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)

DEFAULT_MODEL = "qwen2.5:3b"
# Ollama uses a small context window by default; the tools + prompt alone take ~2,000 tokens.
NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "16384"))
# Low temperature: in tool calling, precision matters more than creativity.
TEMPERATURE = 0.1
# The first call loads the model into memory; on CPU it can take over a minute.
TIMEOUT_S = 600

_ids = itertools.count(1)


class OllamaProvider:
    name = "ollama"

    def __init__(self, model: str | None = None, host: str | None = None, client: ollama.Client | None = None) -> None:
        self.model = model or DEFAULT_MODEL
        self.host = host or os.getenv("OLLAMA_HOST") or "http://localhost:11434"
        self.client = client or ollama.Client(host=self.host, timeout=TIMEOUT_S)

    def generate(self, system: str, history: Sequence[Message], tools: list[dict[str, Any]]) -> ModelResponse:
        messages = [{"role": "system", "content": system}]
        for m in history:
            messages.extend(_to_messages(m))
        try:
            r = self.client.chat(
                model=self.model,
                messages=messages,
                tools=[_to_tool(t) for t in tools],
                options={"num_ctx": NUM_CTX, "temperature": TEMPERATURE},
            )
        except httpx.ConnectError as exc:
            raise ProviderError(
                f"No Ollama server at {self.host}. Start it with `ollama serve` or check OLLAMA_HOST."
            ) from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Ollama at {self.host} did not respond within {TIMEOUT_S} s.") from exc
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise ProviderError(f"The model {self.model} is not downloaded: `ollama pull {self.model}`") from exc
            raise ProviderError(f"Ollama error ({exc.status_code}): {exc.error}") from exc

        calls = [
            ToolCall(id=f"ollama-{next(_ids)}", name=c.function.name, input=_arguments(c.function.arguments))
            for c in (r.message.tool_calls or [])
        ]
        message = AssistantMessage(text=(r.message.content or "").strip(), tool_calls=calls)
        if r.done_reason == "length":
            return ModelResponse(message, "max_tokens")
        return ModelResponse(message, "tool_use" if calls else "end")


def _arguments(arguments: Any) -> dict[str, Any]:
    # Usually a dict; some models send it as JSON text.
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return {}
    return dict(arguments) if isinstance(arguments, dict) else {}


def _to_tool(t: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function",
            "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}


def _to_messages(m: Message) -> list[dict[str, Any]]:
    if isinstance(m, UserMessage):
        return [{"role": "user", "content": m.text}]
    if isinstance(m, AssistantMessage):
        message: dict[str, Any] = {"role": "assistant", "content": m.text}
        if m.tool_calls:
            message["tool_calls"] = [{"function": {"name": c.name, "arguments": c.input}} for c in m.tool_calls]
        return [message]
    # Ollama doesn't use call IDs: results are matched by order and tool name.
    out: list[dict[str, Any]] = [{"role": "tool", "tool_name": r.name, "content": r.content} for r in m.results]
    if m.text:
        out.append({"role": "user", "content": m.text})
    return out
