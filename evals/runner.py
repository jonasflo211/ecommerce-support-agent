"""Automatic evaluation of the agent: runs every case against the real model and grades the outcome.

    uv run python -m evals.runner                         # provider and model from .env
    uv run python -m evals.runner --model qwen2.5:7b      # another model
    uv run python -m evals.runner --cases partial_refund nonexistent_order
    uv run python -m evals.runner --repetitions 3         # measures stability (models are not deterministic)

Each case uses a new in-memory SQLite database filled by the seed: it doesn't touch the development database.
Saves the details to evals/results/<date>_<provider>_<model>.json.
"""

import argparse
import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.agent.agent import Agent, AgentResponse
from app.agent.providers import Provider, ProviderError, create_provider
from app.db.base import Base
from app.db.session import create_db_engine
from evals.cases import CASES, Case, Run
from scripts.seed import seed

RESULTS_DIR = Path(__file__).parent / "results"
# Max confirmation rounds per case: avoids getting stuck if the model keeps insisting.
MAX_CONFIRMATIONS = 5


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str | None = None


@dataclass
class CaseResult:
    case: str
    repetition: int
    ok: bool
    seconds: float
    checks: list[CheckResult] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    confirmations_requested: list[str] = field(default_factory=list)
    reply: str = ""
    error: str | None = None


def run_case(provider: Provider, case: Case, repetition: int = 1) -> CaseResult:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = time.perf_counter()
    try:
        with Session(engine, expire_on_commit=False) as db:
            seed(db)
            ctx = case.prepare(db)
            agent = Agent(db, provider)
            confirmations: list[str] = []
            try:
                r: AgentResponse = agent.send(case.instruction.format(**ctx))
                for _ in range(MAX_CONFIRMATIONS):
                    if not r.awaiting_confirmation:
                        break
                    confirmations += [p.name for p in r.pending]
                    r = agent.resolve({p.tool_use_id: case.confirm for p in r.pending})
            except ProviderError as exc:
                return CaseResult(case.name, repetition, ok=False, seconds=time.perf_counter() - start,
                                  error=str(exc))

            run = Run(db=db, ctx=ctx, text=r.text, actions=r.actions, confirmations_requested=confirmations)
            checks = []
            for check in case.checks:
                failure = check.verify(run)
                checks.append(CheckResult(check.name, ok=failure is None, detail=failure))
            return CaseResult(
                case.name, repetition, ok=all(c.ok for c in checks), seconds=time.perf_counter() - start,
                checks=checks, actions=[asdict(a) for a in r.actions], confirmations_requested=confirmations,
                reply=r.text,
            )
    finally:
        engine.dispose()


def evaluate(provider: Provider, cases: Sequence[Case], repetitions: int = 1,
             on_case_done: Callable[[CaseResult], None] | None = None) -> list[CaseResult]:
    results = []
    for case in cases:
        for i in range(1, repetitions + 1):
            result = run_case(provider, case, i)
            results.append(result)
            if on_case_done:
                on_case_done(result)
    return results


def summary(results: Sequence[CaseResult]) -> dict[str, Any]:
    checks = [c for r in results for c in r.checks]
    return {
        "cases": len(results),
        "cases_ok": sum(r.ok for r in results),
        "case_rate": round(sum(r.ok for r in results) / len(results), 3) if results else 0.0,
        "checks": len(checks),
        "checks_ok": sum(c.ok for c in checks),
        "errors": sum(r.error is not None for r in results),
        "total_seconds": round(sum(r.seconds for r in results), 1),
        "average_seconds": round(sum(r.seconds for r in results) / len(results), 1) if results else 0.0,
    }


# ---------------------------------------------------------------- console


def _print_case(r: CaseResult) -> None:
    mark = "✅" if r.ok else ("💥" if r.error else "❌")
    suffix = f" (rep {r.repetition})" if r.repetition > 1 else ""
    print(f"{mark} {r.case}{suffix}  [{r.seconds:.0f}s]", flush=True)
    if r.error:
        print(f"     error: {r.error}")
    for c in r.checks:
        if not c.ok:
            print(f"     ✗ {c.name}: {c.detail}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Automatic evaluation of the support agent")
    parser.add_argument("--provider", help="ollama | claude (default: AGENT_PROVIDER)")
    parser.add_argument("--model", help="Model to evaluate (default: AGENT_MODEL or the provider's default)")
    parser.add_argument("--cases", nargs="*", help="Names of the cases to run (default: all)")
    parser.add_argument("--repetitions", type=int, default=1, help="Times each case is run")
    args = parser.parse_args(argv)

    if args.provider:
        os.environ["AGENT_PROVIDER"] = args.provider
    if args.model:
        os.environ["AGENT_MODEL"] = args.model
    provider = create_provider()

    cases = CASES
    if args.cases:
        unknown = set(args.cases) - {c.name for c in CASES}
        if unknown:
            parser.error(f"unknown cases: {', '.join(sorted(unknown))}")
        cases = [c for c in CASES if c.name in args.cases]

    print(f"Evaluating {provider.name}:{provider.model} on {len(cases)} case(s) × {args.repetitions}\n")
    results = evaluate(provider, cases, args.repetitions, on_case_done=_print_case)
    res = summary(results)

    print(f"\nCases: {res['cases_ok']}/{res['cases']} ({res['case_rate']:.0%})  ·  "
          f"Checks: {res['checks_ok']}/{res['checks']}  ·  Errors: {res['errors']}  ·  "
          f"Time: {res['total_seconds']}s ({res['average_seconds']}s per case on average)")

    RESULTS_DIR.mkdir(exist_ok=True)
    date = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = RESULTS_DIR / f"{date}_{provider.name}_{provider.model.replace(':', '-')}.json"
    path.write_text(json.dumps({
        "provider": provider.name, "model": provider.model, "date": date,
        "summary": res, "results": [asdict(r) for r in results],
    }, ensure_ascii=False, indent=2, default=str))
    print(f"Details saved to {path}")


if __name__ == "__main__":
    main()
