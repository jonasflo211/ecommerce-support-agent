"""Ejecuta una tool pedida por el modelo: valida la entrada, aplica el control de confirmación y captura errores.

Nunca lanza excepciones hacia el loop del agente: todo error vuelve como ResultadoTool para que el
modelo lo lea y decida qué hacer (corregir parámetros, preguntar al usuario, etc.).
"""

import json
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.tools import TOOLS_POR_NOMBRE
from app.services import ErrorServicio


@dataclass(frozen=True)
class ResultadoTool:
    ok: bool
    datos: Any = None
    error: str | None = None
    # True cuando la acción no se ejecutó porque falta la confirmación humana.
    pendiente_confirmacion: bool = False

    def a_contenido(self) -> str:
        """Texto para el bloque tool_result que vuelve al modelo."""
        if self.pendiente_confirmacion:
            return json.dumps({"estado": "pendiente_confirmacion", "mensaje": self.error}, ensure_ascii=False)
        if not self.ok:
            return json.dumps({"error": self.error}, ensure_ascii=False)
        return json.dumps(self.datos, ensure_ascii=False)


def _errores_legibles(exc: ValidationError) -> str:
    partes = [f"{'.'.join(str(p) for p in e['loc']) or 'entrada'}: {e['msg']}" for e in exc.errors()]
    return "Parámetros inválidos. " + "; ".join(partes)


def requiere_confirmacion(nombre: str, entrada: dict[str, Any]) -> bool:
    """True si la tool existe, su entrada es válida y la acción necesita confirmación humana.

    Con entrada inválida devuelve False: ejecutar() la rechazará sin tocar nada y el modelo verá el error.
    """
    tool = TOOLS_POR_NOMBRE.get(nombre)
    if tool is None:
        return False
    try:
        return tool.requiere_confirmacion(tool.entrada.model_validate(entrada))
    except ValidationError:
        return False


def ejecutar(db: Session, nombre: str, entrada: dict[str, Any], *, confirmado: bool = False) -> ResultadoTool:
    tool = TOOLS_POR_NOMBRE.get(nombre)
    if tool is None:
        return ResultadoTool(ok=False, error=f"La tool {nombre!r} no existe")

    try:
        datos = tool.entrada.model_validate(entrada)
    except ValidationError as exc:
        return ResultadoTool(ok=False, error=_errores_legibles(exc))

    if tool.requiere_confirmacion(datos) and not confirmado:
        return ResultadoTool(
            ok=False,
            pendiente_confirmacion=True,
            error=f"La acción {nombre} requiere confirmación humana. No se ejecutó: describe al usuario "
                  "exactamente qué vas a hacer y pide que lo confirme.",
        )

    try:
        return ResultadoTool(ok=True, datos=tool.funcion(db, datos))
    except ErrorServicio as exc:
        db.rollback()  # deja la sesión limpia si la falla ocurrió a mitad de una escritura
        return ResultadoTool(ok=False, error=exc.mensaje)
