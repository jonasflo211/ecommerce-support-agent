"""Evaluación automática del agente: corre cada caso contra el modelo real y califica el resultado.

    uv run python -m evals.runner                          # proveedor y modelo según .env
    uv run python -m evals.runner --modelo qwen2.5:7b      # otro modelo
    uv run python -m evals.runner --casos reembolso_parcial pedido_inexistente
    uv run python -m evals.runner --repeticiones 3         # mide estabilidad (los modelos no son deterministas)

Cada caso usa una base SQLite en memoria nueva, sembrada con el seed: no toca la base de desarrollo.
Guarda el detalle en evals/resultados/<fecha>_<proveedor>_<modelo>.json.
"""

import argparse
import json
import os
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.agent.agente import Agente, RespuestaAgente
from app.agent.proveedores import ErrorProveedor, Proveedor, crear_proveedor
from app.db.base import Base
from app.db.session import crear_engine
from evals.casos import CASOS, Caso, Ejecucion
from scripts.seed import seed

CARPETA_RESULTADOS = Path(__file__).parent / "resultados"
# Rondas máximas de confirmación por caso: evita quedar atrapado si el modelo insiste.
MAX_CONFIRMACIONES = 5


@dataclass
class ResultadoCheck:
    nombre: str
    ok: bool
    detalle: str | None = None


@dataclass
class ResultadoCaso:
    caso: str
    repeticion: int
    ok: bool
    segundos: float
    checks: list[ResultadoCheck] = field(default_factory=list)
    acciones: list[dict[str, Any]] = field(default_factory=list)
    confirmaciones_pedidas: list[str] = field(default_factory=list)
    respuesta: str = ""
    error: str | None = None


def ejecutar_caso(proveedor: Proveedor, caso: Caso, repeticion: int = 1) -> ResultadoCaso:
    engine = crear_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    inicio = time.perf_counter()
    try:
        with Session(engine, expire_on_commit=False) as db:
            seed(db)
            ctx = caso.preparar(db)
            agente = Agente(db, proveedor)
            confirmaciones: list[str] = []
            try:
                r: RespuestaAgente = agente.enviar(caso.instruccion.format(**ctx))
                for _ in range(MAX_CONFIRMACIONES):
                    if not r.esperando_confirmacion:
                        break
                    confirmaciones += [p.nombre for p in r.pendientes]
                    r = agente.resolver({p.tool_use_id: caso.confirmar for p in r.pendientes})
            except ErrorProveedor as exc:
                return ResultadoCaso(caso.nombre, repeticion, ok=False, segundos=time.perf_counter() - inicio,
                                     error=str(exc))

            ejecucion = Ejecucion(db=db, ctx=ctx, texto=r.texto, acciones=r.acciones,
                                  confirmaciones_pedidas=confirmaciones)
            checks = []
            for check in caso.checks:
                fallo = check.verificar(ejecucion)
                checks.append(ResultadoCheck(check.nombre, ok=fallo is None, detalle=fallo))
            return ResultadoCaso(
                caso.nombre, repeticion, ok=all(c.ok for c in checks), segundos=time.perf_counter() - inicio,
                checks=checks, acciones=[asdict(a) for a in r.acciones], confirmaciones_pedidas=confirmaciones,
                respuesta=r.texto,
            )
    finally:
        engine.dispose()


def evaluar(proveedor: Proveedor, casos: Sequence[Caso], repeticiones: int = 1,
            al_terminar_caso: Any = None) -> list[ResultadoCaso]:
    resultados = []
    for caso in casos:
        for i in range(1, repeticiones + 1):
            resultado = ejecutar_caso(proveedor, caso, i)
            resultados.append(resultado)
            if al_terminar_caso:
                al_terminar_caso(resultado)
    return resultados


def resumen(resultados: Sequence[ResultadoCaso]) -> dict[str, Any]:
    checks = [c for r in resultados for c in r.checks]
    return {
        "casos": len(resultados),
        "casos_ok": sum(r.ok for r in resultados),
        "tasa_casos": round(sum(r.ok for r in resultados) / len(resultados), 3) if resultados else 0.0,
        "checks": len(checks),
        "checks_ok": sum(c.ok for c in checks),
        "errores": sum(r.error is not None for r in resultados),
        "segundos_total": round(sum(r.segundos for r in resultados), 1),
        "segundos_promedio": round(sum(r.segundos for r in resultados) / len(resultados), 1) if resultados else 0.0,
    }


# ---------------------------------------------------------------- consola


def _imprimir_caso(r: ResultadoCaso) -> None:
    marca = "✅" if r.ok else ("💥" if r.error else "❌")
    sufijo = f" (rep {r.repeticion})" if r.repeticion > 1 else ""
    print(f"{marca} {r.caso}{sufijo}  [{r.segundos:.0f}s]", flush=True)
    if r.error:
        print(f"     error: {r.error}")
    for c in r.checks:
        if not c.ok:
            print(f"     ✗ {c.nombre}: {c.detalle}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Evaluación automática del agente de soporte")
    parser.add_argument("--proveedor", help="ollama | claude (por defecto, AGENTE_PROVEEDOR)")
    parser.add_argument("--modelo", help="Modelo a evaluar (por defecto, AGENTE_MODELO o el del proveedor)")
    parser.add_argument("--casos", nargs="*", help="Nombres de casos a correr (por defecto, todos)")
    parser.add_argument("--repeticiones", type=int, default=1, help="Veces que se corre cada caso")
    args = parser.parse_args(argv)

    if args.proveedor:
        os.environ["AGENTE_PROVEEDOR"] = args.proveedor
    if args.modelo:
        os.environ["AGENTE_MODELO"] = args.modelo
    proveedor = crear_proveedor()

    casos = CASOS
    if args.casos:
        desconocidos = set(args.casos) - {c.nombre for c in CASOS}
        if desconocidos:
            parser.error(f"casos desconocidos: {', '.join(sorted(desconocidos))}")
        casos = [c for c in CASOS if c.nombre in args.casos]

    print(f"Evaluando {proveedor.nombre}:{proveedor.modelo} en {len(casos)} caso(s) × {args.repeticiones}\n")
    resultados = evaluar(proveedor, casos, args.repeticiones, al_terminar_caso=_imprimir_caso)
    res = resumen(resultados)

    print(f"\nCasos: {res['casos_ok']}/{res['casos']} ({res['tasa_casos']:.0%})  ·  "
          f"Checks: {res['checks_ok']}/{res['checks']}  ·  Errores: {res['errores']}  ·  "
          f"Tiempo: {res['segundos_total']}s (promedio {res['segundos_promedio']}s por caso)")

    CARPETA_RESULTADOS.mkdir(exist_ok=True)
    fecha = datetime.now().strftime("%Y%m%d-%H%M%S")
    archivo = CARPETA_RESULTADOS / f"{fecha}_{proveedor.nombre}_{proveedor.modelo.replace(':', '-')}.json"
    archivo.write_text(json.dumps({
        "proveedor": proveedor.nombre, "modelo": proveedor.modelo, "fecha": fecha,
        "resumen": res, "resultados": [asdict(r) for r in resultados],
    }, ensure_ascii=False, indent=2, default=str))
    print(f"Detalle guardado en {archivo}")


if __name__ == "__main__":
    main()
