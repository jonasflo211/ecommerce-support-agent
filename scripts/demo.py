"""Demo del agente: una historia corta de soporte con confirmaciones y el log de auditoría al final.

    uv run python -m scripts.demo

Usa el proveedor de .env (Ollama por defecto) y una base SQLite en memoria: no toca tus datos.
El "operador" aprueba la cancelación y rechaza el reembolso grande, para mostrar los dos caminos.
"""

import json
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agente import Agente, RespuestaAgente
from app.agent.cli import _resumen_acciones
from app.agent.proveedores import ErrorProveedor, crear_proveedor
from app.db.base import Base
from app.db.models import AccionLog, EstadoPedido, Pedido
from app.db.session import crear_engine
from evals.casos import crear_pedido
from scripts.seed import seed

GRIS, NEGRITA, FIN = "\033[90m", "\033[1m", "\033[0m"


def _paso(agente: Agente, instruccion: str, aprobar: bool) -> None:
    print(f"\n{NEGRITA}👤 Operador:{FIN} {instruccion}")
    inicio = time.perf_counter()
    r: RespuestaAgente = agente.enviar(instruccion)
    while r.esperando_confirmacion:
        for p in r.pendientes:
            print(f"\n⚠️  El agente pide confirmación para {NEGRITA}{p.nombre}{FIN} "
                  f"{json.dumps(p.entrada, ensure_ascii=False)}")
            print(f"{NEGRITA}👤 Operador:{FIN} {'Sí, adelante.' if aprobar else 'No, no lo apruebo.'}")
        r = agente.resolver({p.tool_use_id: aprobar for p in r.pendientes})
    print(f"\n{NEGRITA}🤖 Agente:{FIN} {r.texto}")
    if resumen := _resumen_acciones(r):
        print(f"\n{resumen}")
    print(f"{GRIS}({time.perf_counter() - inicio:.0f} s){FIN}")


def main() -> None:
    proveedor = crear_proveedor()
    engine = crear_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed(db)
        enviado = db.scalars(select(Pedido).where(Pedido.estado == EstadoPedido.ENVIADO)).first()
        assert enviado is not None
        pagado = crear_pedido(db, EstadoPedido.PAGADO)
        entregado = crear_pedido(db, EstadoPedido.ENTREGADO, total="900000.00")

        print(f"{NEGRITA}Demo del agente de soporte{FIN} — modelo {proveedor.nombre}:{proveedor.modelo}")
        agente = Agente(db, proveedor)
        try:
            _paso(agente, f"¿En qué estado está el pedido {enviado.id} y con qué transportadora va?", aprobar=True)
            _paso(agente, f"El cliente del pedido {pagado.id} se arrepintió de la compra. Cancélalo.", aprobar=True)
            _paso(agente, f"Reembolsa 600000 pesos del pedido {entregado.id}, un producto nunca llegó.", aprobar=False)
        except ErrorProveedor as exc:
            print(f"\n❌ {exc}")
            return

        print(f"\n{NEGRITA}📋 Log de auditoría (acciones_log){FIN}")
        for log in db.scalars(select(AccionLog).order_by(AccionLog.id)):
            estado = "✅" if log.exito else "❌"
            confirmacion = " · con confirmación" if log.requirio_confirmacion else ""
            print(f"  {estado} {log.accion} {json.dumps(log.parametros, ensure_ascii=False)}{confirmacion}")
    engine.dispose()


if __name__ == "__main__":
    main()
