"""Tools del agente: entrada validada con Pydantic, descripción para el modelo y función que la ejecuta.

Cada tool reutiliza app/services, así que aplica las mismas reglas de negocio que la API.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema
from sqlalchemy.orm import Session

from app.db.models import CategoriaTicket, EstadoPedido, EstadoTicket, Pedido, PrioridadTicket
from app.schemas import (
    ClienteOut,
    ComentarioCrear,
    ComentarioOut,
    PedidoOut,
    ReembolsoCrear,
    ReembolsoOut,
    TicketActualizar,
    TicketCrear,
    TicketDetalleOut,
    TicketOut,
)
from app.services import ErrorServicio, clientes, pedidos, reembolsos, reglas, tickets

AUTOR_AGENTE = "agente"

# El modelo envía los montos como string ("150000.00") para que nunca pasen por float.
MontoTool = Annotated[
    Decimal,
    Field(gt=0, max_digits=12, decimal_places=2),
    WithJsonSchema({
        "type": "string",
        "pattern": r"^\d+(\.\d{1,2})?$",
        "description": "Monto en pesos colombianos como string, con hasta 2 decimales. Ej: \"150000.00\"",
    }),
]


class _Entrada(BaseModel):
    # additionalProperties: false en el schema: el modelo no puede inventar parámetros.
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Tool:
    nombre: str
    descripcion: str
    entrada: type[_Entrada]
    funcion: Callable[[Session, Any], Any]
    # Decide, con la entrada ya validada, si la acción necesita confirmación humana antes de ejecutarse.
    requiere_confirmacion: Callable[[Any], bool] = lambda _entrada: False
    # False para las consultas: no cambian nada en la base de datos.
    modifica: bool = True

    def definicion(self) -> dict[str, Any]:
        """Definición en el formato de tools de la API de Claude."""
        return {"name": self.nombre, "description": self.descripcion, "input_schema": _schema(self.entrada)}


def _schema(modelo: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema del modelo, autocontenido y compacto.

    Quita los "title" que agrega Pydantic (solo gastan tokens) y reemplaza cada $ref por su definición:
    los modelos locales pequeños se equivocan con referencias.
    """
    schema = modelo.model_json_schema()
    definiciones_ = schema.pop("$defs", {})

    def limpiar(nodo: Any) -> Any:
        if isinstance(nodo, dict):
            if "$ref" in nodo:
                return limpiar(definiciones_[nodo["$ref"].rsplit("/", 1)[-1]])
            return {k: limpiar(v) for k, v in nodo.items() if k != "title"}
        if isinstance(nodo, list):
            return [limpiar(v) for v in nodo]
        return nodo

    return limpiar(schema)


def _json(modelo: type[BaseModel], obj: Any) -> dict[str, Any]:
    return modelo.model_validate(obj).model_dump(mode="json")


def _siempre(_entrada: Any) -> bool:
    return True


# ---------------------------------------------------------------- consultas


class BuscarClienteEntrada(_Entrada):
    email: str | None = Field(default=None, description="Email exacto del cliente")
    nombre: str | None = Field(default=None, description="Nombre o parte del nombre; no distingue mayúsculas")


def buscar_cliente(db: Session, e: BuscarClienteEntrada) -> list[dict[str, Any]]:
    if not e.email and not e.nombre:
        raise ErrorServicio("Indica email o nombre para buscar al cliente")
    return [_json(ClienteOut, c) for c in clientes.listar(db, email=e.email, nombre=e.nombre, limite=10)]


class ConsultarPedidoEntrada(_Entrada):
    pedido_id: int = Field(description="ID del pedido")


def _detalle_pedido(db: Session, pedido: Pedido) -> dict[str, Any]:
    limite = reglas.fecha_limite_reembolso(pedido)
    try:
        reglas.validar_reembolsable(pedido)
        reembolsable = True
    except ErrorServicio:
        reembolsable = False
    return {
        **_json(PedidoOut, pedido),
        "items": [
            {"producto_id": i.producto_id, "sku": i.producto.sku, "producto": i.producto.nombre,
             "cantidad": i.cantidad, "precio_unitario": str(i.precio_unitario), "subtotal": str(i.subtotal)}
            for i in pedido.items
        ],
        "reembolsos": [_json(ReembolsoOut, r) for r in pedido.reembolsos],
        "disponible_para_reembolso": str(pedido.total - reembolsos.comprometido(db, pedido.id)),
        "reembolsable_hasta": limite.isoformat() if limite and pedido.estado in reglas.ESTADOS_REEMBOLSABLES else None,
        # Calculado aquí con el reloj del servidor: el modelo no necesita saber la fecha de hoy.
        "reembolsable_hoy": reembolsable,
    }


def consultar_pedido(db: Session, e: ConsultarPedidoEntrada) -> dict[str, Any]:
    return _detalle_pedido(db, pedidos.obtener(db, e.pedido_id))


class ListarPedidosClienteEntrada(_Entrada):
    cliente_id: int = Field(description="ID del cliente (búscalo antes con buscar_cliente si no lo tienes)")
    estado: EstadoPedido | None = Field(default=None, description="Filtrar por estado del pedido")


def listar_pedidos_cliente(db: Session, e: ListarPedidosClienteEntrada) -> list[dict[str, Any]]:
    clientes.obtener(db, e.cliente_id)  # 404 claro si el cliente no existe
    return [_json(PedidoOut, p) for p in pedidos.listar(db, cliente_id=e.cliente_id, estado=e.estado, limite=50)]


class ConsultarTicketEntrada(_Entrada):
    ticket_id: int = Field(description="ID del ticket")


def consultar_ticket(db: Session, e: ConsultarTicketEntrada) -> dict[str, Any]:
    return _json(TicketDetalleOut, tickets.obtener(db, e.ticket_id))


class ListarTicketsEntrada(_Entrada):
    cliente_id: int | None = Field(default=None, description="Solo tickets de este cliente")
    pedido_id: int | None = Field(default=None, description="Solo tickets de este pedido")
    estado: EstadoTicket | None = None
    prioridad: PrioridadTicket | None = None
    categoria: CategoriaTicket | None = None


def listar_tickets(db: Session, e: ListarTicketsEntrada) -> list[dict[str, Any]]:
    return [_json(TicketOut, t) for t in tickets.listar(db, **e.model_dump(), limite=50)]


# ---------------------------------------------------------------- tickets


class CrearTicketEntrada(_Entrada):
    cliente_id: int
    pedido_id: int | None = Field(default=None, description="Pedido relacionado, si el caso es sobre un pedido")
    asunto: str = Field(description="Resumen de una línea del problema")
    descripcion: str = Field(description="Detalle del problema en palabras del cliente")
    categoria: CategoriaTicket
    prioridad: PrioridadTicket = Field(
        default=PrioridadTicket.MEDIA,
        description="alta si hay dinero en riesgo o el cliente está sin su producto; critica solo para fraude o cobros duplicados",
    )


def crear_ticket(db: Session, e: CrearTicketEntrada) -> dict[str, Any]:
    return _json(TicketOut, tickets.crear(db, TicketCrear(**e.model_dump())))


class ActualizarTicketEntrada(_Entrada):
    ticket_id: int
    # Sin "cerrado": cerrar tiene su propia tool, que exige confirmación.
    estado: Literal["abierto", "en_progreso", "resuelto"] | None = None
    prioridad: PrioridadTicket | None = None
    asignado_a: str | None = Field(default=None, description="Persona o equipo responsable")


def actualizar_ticket(db: Session, e: ActualizarTicketEntrada) -> dict[str, Any]:
    cambios = TicketActualizar(**e.model_dump(exclude={"ticket_id"}, exclude_none=True))
    return _json(TicketOut, tickets.actualizar(db, e.ticket_id, cambios))


class ComentarTicketEntrada(_Entrada):
    ticket_id: int
    contenido: str = Field(description="Nota interna: qué se revisó, qué se hizo o qué falta")


def comentar_ticket(db: Session, e: ComentarTicketEntrada) -> dict[str, Any]:
    comentario = tickets.comentar(db, e.ticket_id, ComentarioCrear(autor=AUTOR_AGENTE, contenido=e.contenido))
    return _json(ComentarioOut, comentario)


class CerrarTicketEntrada(_Entrada):
    ticket_id: int
    resolucion: str = Field(description="Cómo se resolvió el caso; queda como último comentario del ticket")


def cerrar_ticket(db: Session, e: CerrarTicketEntrada) -> dict[str, Any]:
    # Valida antes de comentar, para no dejar un comentario de cierre en un ticket que no se cierra.
    ticket = tickets.obtener(db, e.ticket_id)
    reglas.validar_cierre_ticket(ticket.id, reembolsos.pendientes_de_ticket(db, ticket.id))
    tickets.comentar(db, e.ticket_id, ComentarioCrear(autor=AUTOR_AGENTE, contenido=f"Cierre: {e.resolucion}"))
    return _json(TicketOut, tickets.actualizar(db, e.ticket_id, TicketActualizar(estado=EstadoTicket.CERRADO)))


# ---------------------------------------------------------------- pedidos y reembolsos


class CancelarPedidoEntrada(_Entrada):
    pedido_id: int
    motivo: str = Field(description="Por qué se cancela, según lo que dijo el cliente")


def cancelar_pedido(db: Session, e: CancelarPedidoEntrada) -> dict[str, Any]:
    return _detalle_pedido(db, pedidos.cancelar(db, e.pedido_id))


class SolicitarReembolsoEntrada(_Entrada):
    pedido_id: int
    monto: MontoTool
    motivo: str
    ticket_id: int | None = Field(default=None, description="Ticket del caso; recomendado para trazabilidad")


def solicitar_reembolso(db: Session, e: SolicitarReembolsoEntrada) -> dict[str, Any]:
    return _json(ReembolsoOut, reembolsos.crear(db, ReembolsoCrear(**e.model_dump())))


class ResolverReembolsoEntrada(_Entrada):
    reembolso_id: int


def aprobar_reembolso(db: Session, e: ResolverReembolsoEntrada) -> dict[str, Any]:
    return _json(ReembolsoOut, reembolsos.aprobar(db, e.reembolso_id))


class RechazarReembolsoEntrada(_Entrada):
    reembolso_id: int
    motivo: str = Field(description="Por qué se rechaza; se registra en el ticket del reembolso si tiene uno")


def rechazar_reembolso(db: Session, e: RechazarReembolsoEntrada) -> dict[str, Any]:
    reembolso = reembolsos.rechazar(db, e.reembolso_id)
    if reembolso.ticket_id is not None:
        tickets.comentar(db, reembolso.ticket_id, ComentarioCrear(
            autor=AUTOR_AGENTE, contenido=f"Reembolso {reembolso.id} rechazado: {e.motivo}"))
    return _json(ReembolsoOut, reembolso)


# ---------------------------------------------------------------- registro

TOOLS: list[Tool] = [
    Tool(
        "buscar_cliente",
        "Busca clientes por email exacto o por nombre parcial. Úsala primero cuando el usuario mencione "
        "a un cliente por nombre o email y necesites su ID para cualquier otra tool. Devuelve hasta 10 coincidencias; "
        "si hay varias, pregunta cuál es antes de actuar.",
        BuscarClienteEntrada, buscar_cliente, modifica=False,
    ),
    Tool(
        "consultar_pedido",
        "Devuelve el detalle de un pedido: estado, fechas, guía, productos, reembolsos existentes, monto aún "
        "disponible para reembolsar, fecha límite de reembolso y si hoy todavía es reembolsable. Úsala antes de cancelar o reembolsar un pedido, "
        "y siempre que el usuario pregunte por el estado o contenido de un pedido.",
        ConsultarPedidoEntrada, consultar_pedido, modifica=False,
    ),
    Tool(
        "listar_pedidos_cliente",
        "Lista los pedidos de un cliente, opcionalmente filtrados por estado. Úsala cuando el usuario hable "
        "de 'su pedido' o 'el último pedido' sin dar el número.",
        ListarPedidosClienteEntrada, listar_pedidos_cliente, modifica=False,
    ),
    Tool(
        "consultar_ticket",
        "Devuelve un ticket con todos sus comentarios. Úsala antes de actualizar o cerrar un ticket para "
        "conocer su historial.",
        ConsultarTicketEntrada, consultar_ticket, modifica=False,
    ),
    Tool(
        "listar_tickets",
        "Lista tickets filtrando por cliente, pedido, estado, prioridad o categoría. Úsala para ver si ya existe "
        "un ticket del caso antes de crear uno nuevo, o cuando pidan un resumen de tickets abiertos o urgentes.",
        ListarTicketsEntrada, listar_tickets, modifica=False,
    ),
    Tool(
        "crear_ticket",
        "Abre un ticket de soporte para un cliente. Úsala cuando el cliente reporte un problema nuevo y no "
        "exista ya un ticket abierto del mismo caso (revísalo con listar_tickets).",
        CrearTicketEntrada, crear_ticket,
    ),
    Tool(
        "actualizar_ticket",
        "Cambia estado (abierto, en_progreso, resuelto), prioridad o responsable de un ticket. "
        "No sirve para cerrar: para eso usa cerrar_ticket.",
        ActualizarTicketEntrada, actualizar_ticket,
    ),
    Tool(
        "comentar_ticket",
        "Agrega una nota interna a un ticket. Úsala para dejar constancia de lo que revisaste o hiciste en el caso.",
        ComentarTicketEntrada, comentar_ticket,
    ),
    Tool(
        "cerrar_ticket",
        "Cierra un ticket dejando la resolución como comentario. Requiere confirmación humana. Falla si el "
        "ticket tiene reembolsos sin aprobar ni rechazar.",
        CerrarTicketEntrada, cerrar_ticket, _siempre,
    ),
    Tool(
        "cancelar_pedido",
        "Cancela un pedido y devuelve sus productos al inventario. Requiere confirmación humana. Solo funciona "
        "con pedidos pendientes de pago o pagados; uno ya enviado no se puede cancelar (ofrece un reembolso "
        "después de la entrega).",
        CancelarPedidoEntrada, cancelar_pedido, _siempre,
    ),
    Tool(
        "solicitar_reembolso",
        "Registra una solicitud de reembolso para un pedido entregado hace 30 días o menos, por un monto que no "
        "supere lo disponible (consúltalo con consultar_pedido). Queda en estado solicitado hasta que se apruebe. "
        f"Montos mayores a {reglas.UMBRAL_CONFIRMACION_REEMBOLSO} requieren confirmación humana.",
        SolicitarReembolsoEntrada, solicitar_reembolso,
        lambda e: reglas.reembolso_requiere_confirmacion(e.monto),
    ),
    Tool(
        "aprobar_reembolso",
        "Aprueba un reembolso solicitado; el dinero se devuelve al cliente. Requiere confirmación humana.",
        ResolverReembolsoEntrada, aprobar_reembolso, _siempre,
    ),
    Tool(
        "rechazar_reembolso",
        "Rechaza un reembolso solicitado y registra el motivo en su ticket. Requiere confirmación humana.",
        RechazarReembolsoEntrada, rechazar_reembolso, _siempre,
    ),
]

TOOLS_POR_NOMBRE: dict[str, Tool] = {t.nombre: t for t in TOOLS}


def definiciones() -> list[dict[str, Any]]:
    """Lista de tools para pasar en `tools=` a la API de Claude. Orden fijo: ayuda al prompt caching."""
    return [t.definicion() for t in TOOLS]
