"""Proveedor Claude (API de Anthropic, de pago)."""

import os
from collections.abc import Sequence
from typing import Any

import anthropic

from app.agent.proveedores import (
    ErrorProveedor,
    Fin,
    LlamadaTool,
    Mensaje,
    MensajeAsistente,
    MensajeResultados,
    MensajeUsuario,
    RespuestaModelo,
)

MODELO_POR_DEFECTO = "claude-opus-5-5"
MAX_TOKENS = 16000
# Si el modelo rechaza la solicitud por sus filtros de seguridad, la API la reintenta con otro modelo.
BETAS: list[Any] = ["server-side-fallback-2026-07-01"]
SIN_CREDENCIALES = "Sin credenciales de la API de Claude: corre `ant auth login` o define ANTHROPIC_API_KEY en .env"


class ProveedorClaude:
    nombre = "claude"

    def __init__(self, modelo: str | None = None, cliente: anthropic.Anthropic | None = None,
                 effort: str | None = None) -> None:
        self.modelo = modelo or MODELO_POR_DEFECTO
        # Hay dinero de por medio: "high" en lugar del "medium" por defecto de Opus 5.5.
        self.effort = effort or os.getenv("AGENTE_EFFORT", "high")
        self._cliente = cliente

    @property
    def cliente(self) -> anthropic.Anthropic:
        if self._cliente is None:
            self._cliente = anthropic.Anthropic()
        return self._cliente

    def generar(self, sistema: str, historial: Sequence[Mensaje], tools: list[dict[str, Any]]) -> RespuestaModelo:
        try:
            r = self.cliente.beta.messages.create(
                model=self.modelo,
                max_tokens=MAX_TOKENS,
                system=sistema,
                tools=tools,  # type: ignore[arg-type]  # el formato neutro es el de Claude
                messages=[_a_mensaje(m) for m in historial],  # type: ignore[misc]
                output_config={"effort": self.effort},  # type: ignore[typeddict-item]
                cache_control={"type": "ephemeral"},  # cachea tools + system + historial entre iteraciones
                betas=BETAS,
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise ErrorProveedor(SIN_CREDENCIALES) from exc
        except TypeError as exc:
            # El SDK lanza TypeError (no AuthenticationError) cuando no encuentra ninguna credencial.
            if "authentication" not in str(exc):
                raise
            raise ErrorProveedor(SIN_CREDENCIALES) from exc
        except anthropic.RateLimitError as exc:
            raise ErrorProveedor("Límite de uso de la API de Claude alcanzado; espera un momento.") from exc
        except anthropic.APIConnectionError as exc:
            raise ErrorProveedor("No hay conexión con la API de Claude.") from exc
        except anthropic.APIStatusError as exc:
            raise ErrorProveedor(f"Error de la API de Claude ({exc.status_code}): {exc.message}") from exc

        llamadas = [LlamadaTool(b.id, b.name, dict(b.input) if isinstance(b.input, dict) else {})
                    for b in r.content if b.type == "tool_use"]
        texto = "\n".join(b.text for b in r.content if b.type == "text").strip()
        mensaje = MensajeAsistente(texto=texto, llamadas=llamadas, crudo=r.content)
        return RespuestaModelo(mensaje, _fin(r.stop_reason, bool(llamadas)))


def _fin(stop_reason: str | None, hay_llamadas: bool) -> Fin:
    if stop_reason == "max_tokens":
        return "max_tokens"
    if stop_reason == "refusal":
        return "rechazo"
    return "tools" if hay_llamadas else "fin"


def _a_mensaje(m: Mensaje) -> dict[str, Any]:
    if isinstance(m, MensajeUsuario):
        return {"role": "user", "content": m.texto}
    if isinstance(m, MensajeAsistente):
        # El contenido original, sin tocar: así se conservan los bloques de thinking.
        return {"role": "assistant", "content": m.crudo if m.crudo is not None else m.texto}
    bloques: list[dict[str, Any]] = []
    for r in m.resultados:
        bloque: dict[str, Any] = {"type": "tool_result", "tool_use_id": r.id, "content": r.contenido}
        if r.es_error:
            bloque["is_error"] = True
        bloques.append(bloque)
    if m.texto:
        bloques.append({"type": "text", "text": m.texto})
    return {"role": "user", "content": bloques}
