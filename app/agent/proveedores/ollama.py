"""Proveedor Ollama: modelo local y gratuito, en este equipo o en otro de la red (OLLAMA_HOST)."""

import itertools
import json
import os
from collections.abc import Sequence
from typing import Any

import httpx
import ollama

from app.agent.proveedores import (
    ErrorProveedor,
    LlamadaTool,
    Mensaje,
    MensajeAsistente,
    MensajeResultados,
    MensajeUsuario,
    RespuestaModelo,
)

MODELO_POR_DEFECTO = "qwen2.5:3b"
# Ollama usa una ventana de contexto chica por defecto; solo las tools + el prompt ocupan ~2.000 tokens.
NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "16384"))
# Temperatura baja: en tool calling importa más la precisión que la creatividad.
TEMPERATURA = 0.1
# La primera llamada carga el modelo en memoria; en CPU puede tardar más de un minuto.
TIMEOUT_S = 600

_ids = itertools.count(1)


class ProveedorOllama:
    nombre = "ollama"

    def __init__(self, modelo: str | None = None, host: str | None = None, cliente: ollama.Client | None = None) -> None:
        self.modelo = modelo or MODELO_POR_DEFECTO
        self.host = host or os.getenv("OLLAMA_HOST") or "http://localhost:11434"
        self.cliente = cliente or ollama.Client(host=self.host, timeout=TIMEOUT_S)

    def generar(self, sistema: str, historial: Sequence[Mensaje], tools: list[dict[str, Any]]) -> RespuestaModelo:
        mensajes = [{"role": "system", "content": sistema}]
        for m in historial:
            mensajes.extend(_a_mensajes(m))
        try:
            r = self.cliente.chat(
                model=self.modelo,
                messages=mensajes,
                tools=[_a_tool(t) for t in tools],
                options={"num_ctx": NUM_CTX, "temperature": TEMPERATURA},
            )
        except httpx.ConnectError as exc:
            raise ErrorProveedor(
                f"No hay servidor de Ollama en {self.host}. Inícialo con `ollama serve` o revisa OLLAMA_HOST."
            ) from exc
        except httpx.TimeoutException as exc:
            raise ErrorProveedor(f"Ollama en {self.host} no respondió en {TIMEOUT_S} s.") from exc
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise ErrorProveedor(f"El modelo {self.modelo} no está descargado: `ollama pull {self.modelo}`") from exc
            raise ErrorProveedor(f"Error de Ollama ({exc.status_code}): {exc.error}") from exc

        llamadas = [
            LlamadaTool(id=f"ollama-{next(_ids)}", nombre=c.function.name, entrada=_argumentos(c.function.arguments))
            for c in (r.message.tool_calls or [])
        ]
        mensaje = MensajeAsistente(texto=(r.message.content or "").strip(), llamadas=llamadas)
        if r.done_reason == "length":
            return RespuestaModelo(mensaje, "max_tokens")
        return RespuestaModelo(mensaje, "tools" if llamadas else "fin")


def _argumentos(arguments: Any) -> dict[str, Any]:
    # Normalmente llega como dict; algunos modelos lo mandan como texto JSON.
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return {}
    return dict(arguments) if isinstance(arguments, dict) else {}


def _a_tool(t: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function",
            "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}


def _a_mensajes(m: Mensaje) -> list[dict[str, Any]]:
    if isinstance(m, MensajeUsuario):
        return [{"role": "user", "content": m.texto}]
    if isinstance(m, MensajeAsistente):
        mensaje: dict[str, Any] = {"role": "assistant", "content": m.texto}
        if m.llamadas:
            mensaje["tool_calls"] = [{"function": {"name": c.nombre, "arguments": c.entrada}} for c in m.llamadas]
        return [mensaje]
    # Ollama no usa IDs de llamada: los resultados se asocian por orden y nombre de la tool.
    salida: list[dict[str, Any]] = [{"role": "tool", "tool_name": r.nombre, "content": r.contenido} for r in m.resultados]
    if m.texto:
        salida.append({"role": "user", "content": m.texto})
    return salida
