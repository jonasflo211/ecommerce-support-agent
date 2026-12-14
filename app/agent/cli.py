"""Chat de consola con el agente: `uv run python -m app.agent.cli`.

Las acciones que requieren confirmación se muestran y se aprueban o rechazan una por una.
"""

import json

import anthropic

from app.agent.agente import Agente, RespuestaAgente
from app.db.session import SessionLocal

SIN_CREDENCIALES = "Sin credenciales de la API de Claude: corre `ant auth login` o define ANTHROPIC_API_KEY en .env"


def _confirmar(respuesta: RespuestaAgente) -> dict[str, bool]:
    decisiones: dict[str, bool] = {}
    for p in respuesta.pendientes:
        print(f"\n⚠️  El agente quiere ejecutar: {p.nombre}")
        print(json.dumps(p.entrada, ensure_ascii=False, indent=2))
        decisiones[p.tool_use_id] = input("¿Confirmas? [s/N] ").strip().lower() in {"s", "si", "sí"}
    return decisiones


def main() -> None:
    print("Agente de soporte. Escribe una instrucción (o 'salir').")
    with SessionLocal() as db:
        agente = Agente(db)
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
            except anthropic.AuthenticationError:
                print(SIN_CREDENCIALES)
                break
            except TypeError as exc:
                # El SDK lanza TypeError (no AuthenticationError) cuando no encuentra ninguna credencial.
                if "authentication" not in str(exc):
                    raise
                print(SIN_CREDENCIALES)
                break
            except anthropic.RateLimitError:
                print("Límite de uso de la API alcanzado; espera un momento y reintenta.")
                continue
            except anthropic.APIConnectionError:
                print("No hay conexión con la API de Claude.")
                continue
            except anthropic.APIStatusError as exc:
                print(f"Error de la API ({exc.status_code}): {exc.message}")
                continue
            print(f"\n{respuesta.texto}")


if __name__ == "__main__":
    main()
