"""Reglas de negocio puras: sin base de datos ni reloj real."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.db.models import EstadoPedido, Pedido
from app.services import ReglaNegocio
from app.services.reglas import (
    reembolso_requiere_confirmacion,
    validar_cierre_ticket,
    validar_reembolsable,
    validar_transicion_pedido,
)

ENTREGA = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def _pedido(estado: EstadoPedido, entregado_en: datetime | None = ENTREGA) -> Pedido:
    return Pedido(id=1, estado=estado, entregado_en=entregado_en, total=Decimal("100.00"))


@pytest.mark.parametrize(("actual", "nuevo"), [
    (EstadoPedido.PENDIENTE_PAGO, EstadoPedido.PAGADO),
    (EstadoPedido.PAGADO, EstadoPedido.CANCELADO),
    (EstadoPedido.ENVIADO, EstadoPedido.ENTREGADO),
    (EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO),
    (EstadoPedido.ENVIADO, EstadoPedido.ENVIADO),  # sin cambio
])
def test_transiciones_validas(actual: EstadoPedido, nuevo: EstadoPedido) -> None:
    validar_transicion_pedido(actual, nuevo)


@pytest.mark.parametrize(("actual", "nuevo"), [
    (EstadoPedido.ENVIADO, EstadoPedido.CANCELADO),  # ya salió de bodega
    (EstadoPedido.PENDIENTE_PAGO, EstadoPedido.ENVIADO),  # se salta el pago
    (EstadoPedido.ENTREGADO, EstadoPedido.PAGADO),  # retrocede
    (EstadoPedido.CANCELADO, EstadoPedido.PAGADO),  # estado final
])
def test_transiciones_invalidas(actual: EstadoPedido, nuevo: EstadoPedido) -> None:
    with pytest.raises(ReglaNegocio):
        validar_transicion_pedido(actual, nuevo)


def test_reembolso_dentro_y_fuera_del_plazo() -> None:
    validar_reembolsable(_pedido(EstadoPedido.ENTREGADO), hoy=ENTREGA + timedelta(days=30))
    with pytest.raises(ReglaNegocio, match="venció"):
        validar_reembolsable(_pedido(EstadoPedido.ENTREGADO), hoy=ENTREGA + timedelta(days=30, seconds=1))


def test_reembolso_acepta_fecha_sin_zona_horaria() -> None:
    # SQLite devuelve fechas sin tzinfo; no debe explotar al compararlas.
    pedido = _pedido(EstadoPedido.ENTREGADO, entregado_en=ENTREGA.replace(tzinfo=None))
    validar_reembolsable(pedido, hoy=ENTREGA + timedelta(days=1))


@pytest.mark.parametrize("estado", [EstadoPedido.PAGADO, EstadoPedido.ENVIADO, EstadoPedido.CANCELADO])
def test_solo_se_reembolsan_pedidos_entregados(estado: EstadoPedido) -> None:
    with pytest.raises(ReglaNegocio, match="entregados"):
        validar_reembolsable(_pedido(estado), hoy=ENTREGA)


def test_umbral_de_confirmacion() -> None:
    assert not reembolso_requiere_confirmacion(Decimal("500000.00"))
    assert reembolso_requiere_confirmacion(Decimal("500000.01"))


def test_cierre_de_ticket() -> None:
    validar_cierre_ticket(1, reembolsos_pendientes=0)
    with pytest.raises(ReglaNegocio, match="sin resolver"):
        validar_cierre_ticket(1, reembolsos_pendientes=2)
