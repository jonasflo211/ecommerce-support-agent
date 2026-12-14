"""Data access logic. Used by the routers and by the agent's tools."""


class ServiceError(Exception):
    """Domain error; the routers translate it into an HTTP response."""

    http_status: int = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    http_status = 404


class Conflict(ServiceError):
    http_status = 409


class BusinessRuleError(Conflict):
    """The operation is well-formed but breaks one of the store's business rules."""
