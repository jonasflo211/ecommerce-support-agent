"""Chat de consola con el agente: `uv run python -m app.agent.cli`.

El proveedor del modelo se elige en .env (AGENTE_PROVEEDOR=ollama | claude).
Las acciones que requieren confirmación se muestran y se aprueban o rechazan una por una.
"""

import json

from app.agent.agente import Agente, RespuestaAgente
from app.agent.proveedores import ErrorProveedor, crear_proveedor
from app.db.session import SessionLocal


def _confirmar(respuesta: RespuestaAgente) -> dict[str, bool]:
    decisiones: dict[str, bool] = {}
    for p in respuesta.pendientes:
        print(f"\n⚠️  El agente quiere ejecutar: {p.nombre}")
        print(json.dumps(p.entrada, ensure_ascii=False, indent=2))
        decisiones[p.tool_use_id] = input("¿Confirmas? [s/N] ").strip().lower() in {"s", "si", "sí"}
    return decisiones


ICONOS = {"ejecutada": "✅", "fallida": "❌", "rechazada": "⛔"}


def _resumen_acciones(respuesta: RespuestaAgente) -> str:
    """Acciones reales del turno, según el sistema. Es la fuente de verdad, no el texto del modelo."""
    lineas = []
    for a in respuesta.acciones:
        if not a.modifica and a.estado == "ejecutada":
            continue  # las consultas exitosas no cambian nada: no hace falta listarlas
        linea = f"  {ICONOS[a.estado]} {a.nombre} {a.estado}"
        if a.detalle:
            linea += f": {a.detalle}"
        lineas.append(linea)
    return "\n".join(["Acciones registradas:", *lineas]) if lineas else ""


def main() -> None:
    proveedor = crear_proveedor()
    print(f"Agente de soporte ({proveedor.nombre}: {proveedor.modelo}). Escribe una instrucción (o 'salir').")
    with SessionLocal() as db:
        agente = Agente(db, proveedor)
        while True:
            try:
                texto = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if texto.lower() in {"salir", "exit", "quit"}:
                break
            if not texto:
                continue
            try:
                respuesta = agente.enviar(texto)
                while respuesta.esperando_confirmacion:
                    if respuesta.texto:
                        print(f"\n{respuesta.texto}")
                    respuesta = agente.resolver(_confirmar(respuesta))
            except ErrorProveedor as exc:
                print(f"\n❌ {exc}")
                continue
            print(f"\n{respuesta.texto}")
            if resumen := _resumen_acciones(respuesta):
                print(f"\n{resumen}")


if __name__ == "__main__":
    main()
