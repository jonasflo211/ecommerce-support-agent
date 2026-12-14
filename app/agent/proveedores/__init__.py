"""Proveedores de modelo para el agente: Claude (API de pago) u Ollama (local, gratis).

El loop del agente trabaja con estos tipos neutros; cada proveedor los traduce al formato de su API.
Se elige con AGENTE_PROVEEDOR en .env ("ollama" por defecto).
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class LlamadaTool:
    id: str
    nombre: str
    entrada: dict[str, Any]


@dataclass(frozen=True)
class ResultadoLlamada:
    id: str
    nombre: str
    contenido: str
    es_error: bool = False


@dataclass(frozen=True)
class MensajeUsuario:
    texto: str


@dataclass(frozen=True)
class MensajeAsistente:
    texto: str
    llamadas: list[LlamadaTool] = field(default_factory=list)
    # Respuesta original del proveedor. Claude la necesita intacta (bloques de thinking) en el historial.
    crudo: Any = None


@dataclass(frozen=True)
class MensajeResultados:
    """Resultados de las tools de un turno, opcionalmente seguidos de un texto nuevo del operador."""

    resultados: list[ResultadoLlamada]
    texto: str | None = None


Mensaje = MensajeUsuario | MensajeAsistente | MensajeResultados

# fin: respuesta final · tools: pide ejecutar tools · max_tokens: se cortó · rechazo: el modelo se negó
Fin = Literal["fin", "tools", "max_tokens", "rechazo"]


@dataclass(frozen=True)
class RespuestaModelo:
    mensaje: MensajeAsistente
    fin: Fin


class ErrorProveedor(Exception):
    """Falla al hablar con el modelo (sin credenciales, servidor caído, modelo no descargado...)."""


class Proveedor(Protocol):
    nombre: str
    modelo: str

    def generar(self, sistema: str, historial: Sequence[Mensaje], tools: list[dict[str, Any]]) -> RespuestaModelo:
        """Pide la siguiente respuesta. `tools` va en formato neutro: name, description, input_schema."""
        ...


def crear_proveedor() -> Proveedor:
    """Proveedor según AGENTE_PROVEEDOR (ollama | claude) y AGENTE_MODELO."""
    nombre = os.getenv("AGENTE_PROVEEDOR", "ollama").strip().lower()
    modelo = os.getenv("AGENTE_MODELO") or None
    if nombre == "ollama":
        from app.agent.proveedores.ollama import ProveedorOllama

        return ProveedorOllama(modelo=modelo)
    if nombre == "claude":
        from app.agent.proveedores.claude import ProveedorClaude

        return ProveedorClaude(modelo=modelo)
    raise ValueError(f"AGENTE_PROVEEDOR desconocido: {nombre!r} (usa 'ollama' o 'claude')")
