from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import acciones, clientes, pedidos, productos, reembolsos, tickets
from app.services import ErrorServicio

app = FastAPI(
    title="E-commerce Support Agent",
    description="API de soporte de una tienda online: clientes, productos, pedidos, tickets y reembolsos.",
    version="0.1.0",
)

for modulo in (clientes, productos, pedidos, tickets, reembolsos, acciones):
    app.include_router(modulo.router)


@app.exception_handler(ErrorServicio)
async def manejar_error_servicio(_request: Request, exc: ErrorServicio) -> JSONResponse:
    """Traduce los errores de dominio de los services a respuestas HTTP."""
    return JSONResponse(status_code=exc.codigo_http, content={"detail": exc.mensaje})


@app.get("/health", tags=["sistema"])
def health() -> dict[str, str]:
    return {"status": "ok"}
