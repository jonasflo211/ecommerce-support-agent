from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import actions, customers, orders, products, refunds, tickets
from app.services import ServiceError

app = FastAPI(
    title="E-commerce Support Agent",
    description="Support API for an online store: customers, products, orders, tickets and refunds.",
    version="0.1.0",
)

for module in (customers, products, orders, tickets, refunds, actions):
    app.include_router(module.router)


@app.exception_handler(ServiceError)
async def handle_service_error(_request: Request, exc: ServiceError) -> JSONResponse:
    """Translate the services' domain errors into HTTP responses."""
    return JSONResponse(status_code=exc.http_status, content={"detail": exc.message})


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}
