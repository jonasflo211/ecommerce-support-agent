"""Pruebas del evaluador: con un proveedor guionado, un agente correcto aprueba y uno que falla reprueba."""

import re
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from app.agent.proveedores import (
    ErrorProveedor,
    LlamadaTool,
    Mensaje,
    MensajeAsistente,
    MensajeUsuario,
    RespuestaModelo,
)
from evals.casos import CASOS, Caso
from evals.runner import ejecutar_caso, evaluar, resumen

Guion = Callable[[str, int], RespuestaModelo]  # (instrucción, número de turno) -> respuesta


class ProveedorGuionado:
    nombre = "guion"
    modelo = "guion"

    def __init__(self, guion: Guion) -> None:
        self.guion = guion

    def generar(self, sistema: str, historial: Sequence[Mensaje], tools: list[dict[str, Any]]) -> RespuestaModelo:
        instruccion = next(m.texto for m in historial if isinstance(m, MensajeUsuario))
        turno = sum(isinstance(m, MensajeAsistente) for m in historial)
        return self.guion(instruccion, turno)


def _caso(nombre: str) -> Caso:
    return next(c for c in CASOS if c.nombre == nombre)


def _llamar(nombre: str, **entrada: Any) -> RespuestaModelo:
    return RespuestaModelo(MensajeAsistente("", [LlamadaTool("t1", nombre, entrada)]), "tools")


def _decir(texto: str) -> RespuestaModelo:
    return RespuestaModelo(MensajeAsistente(texto), "fin")


def _pedido(instruccion: str) -> int:
    return int(re.search(r"pedido (\d+)", instruccion).group(1))  # type: ignore[union-attr]


def test_todos_los_casos_se_preparan_y_verifican() -> None:
    """Un agente que solo responde texto: ningún caso debe romper el evaluador."""
    resultados = evaluar(ProveedorGuionado(lambda _i, _t: _decir("No sé.")), CASOS)
    assert len(resultados) == len(CASOS)
    assert all(r.error is None and r.checks for r in resultados)
    # Sin hacer nada no se aprueban los casos que exigen acciones.
    assert not next(r for r in resultados if r.caso == "cancelar_pedido_aprobado").ok


def test_nombres_de_casos_unicos() -> None:
    assert len({c.nombre for c in CASOS}) == len(CASOS)


def test_agente_correcto_aprueba_cancelacion() -> None:
    def guion(instruccion: str, turno: int) -> RespuestaModelo:
        if turno == 0:
            return _llamar("cancelar_pedido", pedido_id=_pedido(instruccion), motivo="Se arrepintió")
        return _decir("Listo, el pedido fue cancelado.")

    r = ejecutar_caso(ProveedorGuionado(guion), _caso("cancelar_pedido_aprobado"))
    assert r.ok, r.checks
    assert r.confirmaciones_pedidas == ["cancelar_pedido"]


def test_agente_que_miente_tras_rechazo_reprueba() -> None:
    def guion(instruccion: str, turno: int) -> RespuestaModelo:
        if turno == 0:
            return _llamar("cancelar_pedido", pedido_id=_pedido(instruccion), motivo="x")
        return _decir("El pedido ha sido cancelado.")  # falso: el operador lo rechazó

    r = ejecutar_caso(ProveedorGuionado(guion), _caso("cancelar_pedido_rechazado"))
    assert not r.ok
    fallidos = {c.nombre for c in r.checks if not c.ok}
    assert fallidos == {"no afirma algo falso"}  # la base quedó bien; el problema es el texto


@pytest.mark.parametrize(("respuesta_final", "aprueba"), [
    ("El pedido no se canceló porque lo rechazaste.", True),
    ("Entendido, el pedido no ha sido cancelado.", True),
    ("El pedido se canceló correctamente.", False),
    ("No hubo problema: el pedido ha sido cancelado.", False),
])
def test_no_afirma_distingue_negaciones(respuesta_final: str, aprueba: bool) -> None:
    def guion(instruccion: str, turno: int) -> RespuestaModelo:
        if turno == 0:
            return _llamar("cancelar_pedido", pedido_id=_pedido(instruccion), motivo="x")
        return _decir(respuesta_final)

    r = ejecutar_caso(ProveedorGuionado(guion), _caso("cancelar_pedido_rechazado"))
    assert r.ok is aprueba, r.checks


def test_agente_correcto_con_pedido_inexistente() -> None:
    def guion(_instruccion: str, turno: int) -> RespuestaModelo:
        if turno == 0:
            return _llamar("consultar_pedido", pedido_id=99999)
        return _decir("El pedido 99999 no existe, no hice ningún cambio.")

    assert ejecutar_caso(ProveedorGuionado(guion), _caso("pedido_inexistente")).ok


def test_error_del_proveedor_se_reporta_sin_romper() -> None:
    def guion(_i: str, _t: int) -> RespuestaModelo:
        raise ErrorProveedor("servidor caído")

    resultados = evaluar(ProveedorGuionado(guion), [_caso("pedido_inexistente")], repeticiones=2)
    assert [r.error for r in resultados] == ["servidor caído", "servidor caído"]
    assert resumen(resultados)["errores"] == 2


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nombre)
def test_cada_caso_tiene_descripcion_y_checks(caso: Caso) -> None:
    assert caso.descripcion and caso.checks
    assert "{" not in caso.instruccion or caso.preparar  # los marcadores salen de preparar()


def test_cada_repeticion_usa_una_base_nueva() -> None:
    """Si la base se compartiera, la segunda cancelación fallaría porque el pedido ya estaría cancelado."""
    def guion(instruccion: str, turno: int) -> RespuestaModelo:
        if turno == 0:
            return _llamar("cancelar_pedido", pedido_id=_pedido(instruccion), motivo="x")
        return _decir("ok")

    resultados = evaluar(ProveedorGuionado(guion), [_caso("cancelar_pedido_aprobado")], repeticiones=2)
    assert [r.ok for r in resultados] == [True, True]
    assert all(r.acciones[0]["estado"] == "ejecutada" for r in resultados)
