"""Lógica de acceso a datos. La usan los routers (Fase 2) y las tools del agente (Fase 3)."""


class ErrorServicio(Exception):
    """Error de dominio; los routers lo traducen a una respuesta HTTP."""

    codigo_http: int = 400

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class NoEncontrado(ErrorServicio):
    codigo_http = 404


class Conflicto(ErrorServicio):
    codigo_http = 409


class ReglaNegocio(Conflicto):
    """La operación es válida en forma pero viola una regla de negocio de la tienda."""
