"""Reglas de negocio de la tienda. Funciones puras: reciben datos y lanzan ReglaNegocio si no se cumplen."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.db.models import EstadoPedido, Pedido, ahora
from app.services import ReglaNegocio

# Los pedidos solo avanzan en orden; cancelado y devuelto son estados finales.
TRANSICIONES_PEDIDO: dict[EstadoPedido, set[EstadoPedido]] = {
    EstadoPedido.PENDIENTE_PAGO: {EstadoPedido.PAGADO, EstadoPedido.CANCELADO},
    EstadoPedido.PAGADO: {EstadoPedido.ENVIADO, EstadoPedido.CANCELADO},
    EstadoPedido.ENVIADO: {EstadoPedido.ENTREGADO},
    EstadoPedido.ENTREGADO: {EstadoPedido.DEVUELTO},
    EstadoPedido.CANCELADO: set(),
    EstadoPedido.DEVUELTO: set(),
}

ESTADOS_REEMBOLSABLES = {EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO}
DIAS_MAX_REEMBOLSO = 30
# Reembolsos por encima de este monto requieren confirmación humana antes de solicitarse.
UMBRAL_CONFIRMACION_REEMBOLSO = Decimal("500000.00")


def _con_zona(fecha: datetime) -> datetime:
    # SQLite devuelve fechas sin zona horaria; todas se guardan en UTC.
    return fecha if fecha.tzinfo is not None else fecha.replace(tzinfo=UTC)


def validar_transicion_pedido(actual: EstadoPedido, nuevo: EstadoPedido) -> None:
    if nuevo == actual:
        return
    if nuevo not in TRANSICIONES_PEDIDO[actual]:
        permitidos = ", ".join(sorted(TRANSICIONES_PEDIDO[actual])) or "ninguno (estado final)"
        raise ReglaNegocio(f"Un pedido {actual} no puede pasar a {nuevo}. Estados permitidos: {permitidos}")


def fecha_limite_reembolso(pedido: Pedido) -> datetime | None:
    """Último instante en que el pedido puede reembolsarse; None si aún no se ha entregado."""
    if pedido.entregado_en is None:
        return None
    return _con_zona(pedido.entregado_en) + timedelta(days=DIAS_MAX_REEMBOLSO)


def validar_reembolsable(pedido: Pedido, hoy: datetime | None = None) -> None:
    """Solo se reembolsan pedidos entregados, dentro de los 30 días siguientes a la entrega."""
    if pedido.estado not in ESTADOS_REEMBOLSABLES:
        raise ReglaNegocio(f"El pedido {pedido.id} está {pedido.estado}; solo se reembolsan pedidos entregados")
    limite = fecha_limite_reembolso(pedido)
    if limite is None:
        raise ReglaNegocio(f"El pedido {pedido.id} no tiene fecha de entrega registrada")
    if _con_zona(hoy or ahora()) > limite:
        raise ReglaNegocio(
            f"El plazo de reembolso del pedido {pedido.id} venció el {limite:%Y-%m-%d} "
            f"({DIAS_MAX_REEMBOLSO} días tras la entrega)"
        )


def reembolso_requiere_confirmacion(monto: Decimal) -> bool:
    return monto > UMBRAL_CONFIRMACION_REEMBOLSO


def validar_cierre_ticket(ticket_id: int, reembolsos_pendientes: int) -> None:
    if reembolsos_pendientes:
        raise ReglaNegocio(
            f"El ticket {ticket_id} tiene {reembolsos_pendientes} reembolso(s) sin resolver; apruébalos o recházalos antes de cerrarlo"
        )
