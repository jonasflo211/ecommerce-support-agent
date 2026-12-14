"""Loop del agente con tool calling sobre la API de Claude.

Loop manual (no el Tool Runner del SDK) porque necesitamos pausar antes de las acciones que requieren
confirmación humana y, en la Fase 5, registrar cada acción.

Uso:
    agente = Agente(db)
    r = agente.enviar("Cancela el pedido 12, el cliente se arrepintió")
    if r.pendientes:            # el loop está en pausa esperando a un humano
        r = agente.resolver({p.tool_use_id: True for p in r.pendientes})
    print(r.texto)
"""

import os
from dataclasses import dataclass, field
from typing import Any

import anthropic
from sqlalchemy.orm import Session

from app.agent import ejecutor
from app.agent.prompt import SYSTEM_PROMPT
from app.agent.tools import definiciones

MODELO = os.getenv("AGENTE_MODELO", "claude-opus-5-5")
# Esfuerzo de razonamiento: hay dinero de por medio, así que "high" en lugar del "medium" por defecto.
EFFORT = os.getenv("AGENTE_EFFORT", "high")
MAX_TOKENS = 16000
# Tope de llamadas al modelo por instrucción: evita loops sin fin si algo sale mal.
MAX_ITERACIONES = 15
# Si el modelo rechaza la solicitud por sus filtros de seguridad, la API la reintenta con otro modelo.
BETAS: list[Any] = ["server-side-fallback-2026-07-01"]


@dataclass(frozen=True)
class AccionPendiente:
    """Una llamada a tool que espera aprobación humana antes de ejecutarse."""

    tool_use_id: str
    nombre: str
    entrada: dict[str, Any]


@dataclass
class RespuestaAgente:
    texto: str
    pendientes: list[AccionPendiente] = field(default_factory=list)

    @property
    def esperando_confirmacion(self) -> bool:
        return bool(self.pendientes)


class Agente:
    def __init__(self, db: Session, cliente: anthropic.Anthropic | None = None, modelo: str = MODELO) -> None:
        self.db = db
        self.cliente = cliente or anthropic.Anthropic()
        self.modelo = modelo
        self.mensajes: list[dict[str, Any]] = []
        self._tools = definiciones()
        # Mientras hay acciones pendientes: resultados ya listos del mismo turno y las acciones en espera.
        self._resultados_parciales: list[dict[str, Any]] = []
        self._pendientes: list[AccionPendiente] = []

    # ------------------------------------------------------------ API pública

    def enviar(self, texto: str) -> RespuestaAgente:
        """Manda una instrucción del operador y corre el loop hasta respuesta final o confirmación pendiente."""
        if self._pendientes:
            # El operador escribió en vez de confirmar: las acciones pendientes cuentan como no aprobadas.
            resultados = self._cerrar_pendientes(
                {p.tool_use_id: False for p in self._pendientes},
                motivo="El operador no la confirmó y envió una nueva instrucción.",
            )
            self.mensajes.append({"role": "user", "content": [*resultados, {"type": "text", "text": texto}]})
        else:
            self.mensajes.append({"role": "user", "content": texto})
        return self._loop()

    def resolver(self, decisiones: dict[str, bool]) -> RespuestaAgente:
        """Aplica la decisión del operador (tool_use_id -> aprobada) sobre las acciones pendientes y sigue."""
        if not self._pendientes:
            raise RuntimeError("No hay acciones pendientes de confirmación")
        faltan = {p.tool_use_id for p in self._pendientes} - decisiones.keys()
        if faltan:
            raise ValueError(f"Falta decidir sobre: {', '.join(sorted(faltan))}")
        self.mensajes.append({"role": "user", "content": self._cerrar_pendientes(decisiones)})
        return self._loop()

    # ------------------------------------------------------------ loop

    def _loop(self) -> RespuestaAgente:
        for _ in range(MAX_ITERACIONES):
            respuesta = self._llamar_modelo()
            texto = _texto(respuesta.content)

            # Estos turnos no se guardan: pueden traer un tool_use truncado sin tool_result, y la API
            # rechazaría el siguiente mensaje. Una llamada truncada puede verse válida: nunca se ejecuta.
            if respuesta.stop_reason == "refusal":
                return RespuestaAgente(texto or "El modelo no pudo procesar esta solicitud.")
            if respuesta.stop_reason == "max_tokens":
                return RespuestaAgente(texto or "La respuesta se cortó por longitud. Intenta una instrucción más acotada.")

            # Se guarda el contenido completo (incluidos los bloques de thinking): el historial solo crece.
            self.mensajes.append({"role": "assistant", "content": respuesta.content})

            llamadas = [b for b in respuesta.content if b.type == "tool_use"]
            if not llamadas:
                return RespuestaAgente(texto)

            listos, pendientes = self._procesar_llamadas(llamadas)
            if pendientes:
                self._resultados_parciales, self._pendientes = listos, pendientes
                return RespuestaAgente(texto, pendientes)
            # Todos los resultados del turno van juntos en un solo mensaje.
            self.mensajes.append({"role": "user", "content": listos})

        return RespuestaAgente("Se alcanzó el límite de pasos para esta instrucción; revisa el estado y vuelve a intentarlo.")

    def _llamar_modelo(self) -> Any:
        return self.cliente.beta.messages.create(
            model=self.modelo,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=self._tools,  # type: ignore[arg-type]
            messages=self.mensajes,  # type: ignore[arg-type]
            output_config={"effort": EFFORT},  # type: ignore[typeddict-item]
            cache_control={"type": "ephemeral"},  # cachea tools + system + historial entre iteraciones
            betas=BETAS,
            fallbacks="default",
        )

    def _procesar_llamadas(self, llamadas: list[Any]) -> tuple[list[dict[str, Any]], list[AccionPendiente]]:
        """Ejecuta las llamadas que no necesitan confirmación; aparta las que sí."""
        listos: list[dict[str, Any]] = []
        pendientes: list[AccionPendiente] = []
        for llamada in llamadas:
            entrada = dict(llamada.input) if isinstance(llamada.input, dict) else {}
            if ejecutor.requiere_confirmacion(llamada.name, entrada):
                pendientes.append(AccionPendiente(llamada.id, llamada.name, entrada))
            else:
                listos.append(_tool_result(llamada.id, ejecutor.ejecutar(self.db, llamada.name, entrada)))
        return listos, pendientes

    def _cerrar_pendientes(self, decisiones: dict[str, bool],
                           motivo: str = "El operador rechazó la acción.") -> list[dict[str, Any]]:
        resultados = list(self._resultados_parciales)
        for p in self._pendientes:
            if decisiones.get(p.tool_use_id):
                resultado = ejecutor.ejecutar(self.db, p.nombre, p.entrada, confirmado=True)
                resultados.append(_tool_result(p.tool_use_id, resultado))
            else:
                resultados.append({"type": "tool_result", "tool_use_id": p.tool_use_id, "is_error": True,
                                   "content": f"No ejecutada. {motivo} No la repitas sin preguntar."})
        self._resultados_parciales, self._pendientes = [], []
        return resultados


def _tool_result(tool_use_id: str, resultado: ejecutor.ResultadoTool) -> dict[str, Any]:
    bloque: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": resultado.a_contenido()}
    if not resultado.ok:
        bloque["is_error"] = True
    return bloque


def _texto(contenido: list[Any]) -> str:
    return "\n".join(b.text for b in contenido if b.type == "text").strip()
