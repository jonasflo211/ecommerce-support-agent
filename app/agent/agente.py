"""Loop del agente con tool calling, independiente del proveedor del modelo (Claude u Ollama).

Loop manual porque necesitamos pausar antes de las acciones que requieren confirmación humana y,
en la Fase 5, registrar cada acción.

Uso:
    agente = Agente(db)         # proveedor según AGENTE_PROVEEDOR en .env
    r = agente.enviar("Cancela el pedido 12, el cliente se arrepintió")
    if r.pendientes:            # el loop está en pausa esperando a un humano
        r = agente.resolver({p.tool_use_id: True for p in r.pendientes})
    print(r.texto)
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.agent import ejecutor
from app.agent.prompt import SYSTEM_PROMPT
from app.agent.proveedores import (
    LlamadaTool,
    Mensaje,
    MensajeResultados,
    MensajeUsuario,
    Proveedor,
    ResultadoLlamada,
    crear_proveedor,
)
from app.agent.tools import TOOLS_POR_NOMBRE, definiciones
from app.db.models import AccionLog

# Tope de llamadas al modelo por instrucción: evita loops sin fin si algo sale mal.
MAX_ITERACIONES = 15
# Largo máximo del resultado guardado en acciones_log (las consultas pueden devolver listas largas).
MAX_RESULTADO_LOG = 2000

EstadoAccion = Literal["ejecutada", "fallida", "rechazada"]


@dataclass(frozen=True)
class AccionPendiente:
    """Una llamada a tool que espera aprobación humana antes de ejecutarse."""

    tool_use_id: str
    nombre: str
    entrada: dict[str, Any]


@dataclass(frozen=True)
class AccionRealizada:
    """Lo que de verdad pasó con una llamada a tool, según el sistema (no según el texto del modelo)."""

    nombre: str
    entrada: dict[str, Any]
    estado: EstadoAccion
    requirio_confirmacion: bool
    modifica: bool
    detalle: str | None = None


@dataclass
class RespuestaAgente:
    texto: str
    pendientes: list[AccionPendiente] = field(default_factory=list)
    # Todas las llamadas a tools desde que el operador dio la instrucción (incluye las de antes de confirmar).
    acciones: list[AccionRealizada] = field(default_factory=list)

    @property
    def esperando_confirmacion(self) -> bool:
        return bool(self.pendientes)


class Agente:
    def __init__(self, db: Session, proveedor: Proveedor | None = None) -> None:
        self.db = db
        self.proveedor = proveedor or crear_proveedor()
        self.historial: list[Mensaje] = []
        self._tools = definiciones()
        # Mientras hay acciones pendientes: resultados ya listos del mismo turno y las acciones en espera.
        self._resultados_parciales: list[ResultadoLlamada] = []
        self._pendientes: list[AccionPendiente] = []
        self._instruccion: str | None = None
        self._acciones: list[AccionRealizada] = []

    # ------------------------------------------------------------ API pública

    def enviar(self, texto: str) -> RespuestaAgente:
        """Manda una instrucción del operador y corre el loop hasta respuesta final o confirmación pendiente."""
        self._acciones = []
        if self._pendientes:
            # El operador escribió en vez de confirmar: las acciones pendientes cuentan como no aprobadas.
            resultados = self._cerrar_pendientes(
                {p.tool_use_id: False for p in self._pendientes},
                motivo="El operador no la confirmó y envió una nueva instrucción.",
            )
            self.historial.append(MensajeResultados(resultados, texto=texto))
        else:
            self.historial.append(MensajeUsuario(texto))
        self._instruccion = texto
        return self._loop()

    def resolver(self, decisiones: dict[str, bool]) -> RespuestaAgente:
        """Aplica la decisión del operador (tool_use_id -> aprobada) sobre las acciones pendientes y sigue."""
        if not self._pendientes:
            raise RuntimeError("No hay acciones pendientes de confirmación")
        faltan = {p.tool_use_id for p in self._pendientes} - decisiones.keys()
        if faltan:
            raise ValueError(f"Falta decidir sobre: {', '.join(sorted(faltan))}")
        self.historial.append(MensajeResultados(self._cerrar_pendientes(decisiones)))
        return self._loop()

    # ------------------------------------------------------------ loop

    def _loop(self) -> RespuestaAgente:
        respuesta = self._loop_interno()
        respuesta.acciones = list(self._acciones)
        return respuesta

    def _loop_interno(self) -> RespuestaAgente:
        for _ in range(MAX_ITERACIONES):
            respuesta = self.proveedor.generar(SYSTEM_PROMPT, self.historial, self._tools)
            mensaje = respuesta.mensaje

            # Estos turnos no se guardan: pueden traer una llamada a tool truncada sin resultado, y el
            # siguiente mensaje sería inválido. Una llamada truncada puede verse válida: nunca se ejecuta.
            if respuesta.fin == "rechazo":
                return RespuestaAgente(mensaje.texto or "El modelo no pudo procesar esta solicitud.")
            if respuesta.fin == "max_tokens":
                return RespuestaAgente(mensaje.texto or "La respuesta se cortó por longitud. Intenta una instrucción más acotada.")

            self.historial.append(mensaje)
            if not mensaje.llamadas:
                return RespuestaAgente(mensaje.texto)

            listos, pendientes = self._procesar_llamadas(mensaje.llamadas)
            if pendientes:
                self._resultados_parciales, self._pendientes = listos, pendientes
                return RespuestaAgente(mensaje.texto, pendientes)
            # Todos los resultados del turno van juntos en un solo mensaje.
            self.historial.append(MensajeResultados(listos))

        return RespuestaAgente("Se alcanzó el límite de pasos para esta instrucción; revisa el estado y vuelve a intentarlo.")

    def _procesar_llamadas(self, llamadas: list[LlamadaTool]) -> tuple[list[ResultadoLlamada], list[AccionPendiente]]:
        """Ejecuta las llamadas que no necesitan confirmación; aparta las que sí."""
        listos: list[ResultadoLlamada] = []
        pendientes: list[AccionPendiente] = []
        for llamada in llamadas:
            if ejecutor.requiere_confirmacion(llamada.nombre, llamada.entrada):
                pendientes.append(AccionPendiente(llamada.id, llamada.nombre, llamada.entrada))
            else:
                resultado = ejecutor.ejecutar(self.db, llamada.nombre, llamada.entrada)
                self._registrar(llamada.nombre, llamada.entrada, resultado, requirio_confirmacion=False)
                listos.append(_resultado(llamada.id, llamada.nombre, resultado))
        return listos, pendientes

    def _cerrar_pendientes(self, decisiones: dict[str, bool],
                           motivo: str = "El operador rechazó la acción.") -> list[ResultadoLlamada]:
        resultados = list(self._resultados_parciales)
        for p in self._pendientes:
            if decisiones.get(p.tool_use_id):
                resultado = ejecutor.ejecutar(self.db, p.nombre, p.entrada, confirmado=True)
                self._registrar(p.nombre, p.entrada, resultado, requirio_confirmacion=True)
                resultados.append(_resultado(p.tool_use_id, p.nombre, resultado))
            else:
                self._registrar(p.nombre, p.entrada, None, requirio_confirmacion=True, detalle=motivo)
                resultados.append(ResultadoLlamada(p.tool_use_id, p.nombre, es_error=True, contenido=(
                    f"ACCIÓN NO EJECUTADA: {p.nombre} no se realizó. {motivo} Nada cambió en la base de datos. "
                    "Dile al operador que la acción no se hizo y no la repitas sin preguntar."
                )))
        self._resultados_parciales, self._pendientes = [], []
        return resultados


    def _registrar(self, nombre: str, entrada: dict[str, Any], resultado: ejecutor.ResultadoTool | None, *,
                   requirio_confirmacion: bool, detalle: str | None = None) -> None:
        """Guarda la llamada en acciones_log y en la lista de acciones de la respuesta.

        resultado=None significa que el operador la rechazó y no se ejecutó.
        """
        if resultado is None:
            estado: EstadoAccion = "rechazada"
            texto = f"Rechazada: {detalle}"
        elif resultado.ok:
            estado, texto = "ejecutada", resultado.a_contenido()[:MAX_RESULTADO_LOG]
        else:
            estado, texto = "fallida", resultado.error or "Error"
            detalle = resultado.error
        tool = TOOLS_POR_NOMBRE.get(nombre)
        ticket_id, pedido_id = _ids_relacionados(nombre, entrada, resultado.datos if resultado and resultado.ok else None)

        self.db.add(AccionLog(
            accion=nombre, ticket_id=ticket_id, pedido_id=pedido_id, parametros=entrada, resultado=texto,
            exito=estado == "ejecutada", requirio_confirmacion=requirio_confirmacion,
            instruccion_original=self._instruccion,
        ))
        self.db.commit()
        self._acciones.append(AccionRealizada(nombre, entrada, estado, requirio_confirmacion,
                                              modifica=tool.modifica if tool else False, detalle=detalle))


def _ids_relacionados(nombre: str, entrada: dict[str, Any], datos: Any) -> tuple[int | None, int | None]:
    """ticket_id y pedido_id de la acción, para poder filtrar el log por caso."""

    def entero(valor: Any) -> int | None:
        return valor if isinstance(valor, int) and not isinstance(valor, bool) else None

    ticket_id, pedido_id = entero(entrada.get("ticket_id")), entero(entrada.get("pedido_id"))
    if isinstance(datos, dict):
        ticket_id = ticket_id or entero(datos.get("ticket_id"))
        pedido_id = pedido_id or entero(datos.get("pedido_id"))
        if nombre == "crear_ticket":
            ticket_id = entero(datos.get("id"))
    return ticket_id, pedido_id


def _resultado(id_: str, nombre: str, resultado: ejecutor.ResultadoTool) -> ResultadoLlamada:
    return ResultadoLlamada(id_, nombre, resultado.a_contenido(), es_error=not resultado.ok)
