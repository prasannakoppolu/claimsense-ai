"""Evaluation gate CLI.

    python -m claimsense.evals --repeats 3 --report reports/eval.json

Runs every case through the real pipeline with the OpenAI Agents SDK, `--repeats`
times. The gate is judged on the WORST repeat (SC-1). Exit codes:
    0  gate passed
    1  gate failed (CI blocks the image push)
    2  no evidence could be produced (e.g. OPENAI_API_KEY missing) - also blocks the push
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from claimsense.agents.runner import AgentsSdkProvider
from claimsense.config import REPO_ROOT, Settings
from claimsense.evals.harness import load_cases, run_case
from claimsense.evals.scoring import SuiteReport, Thresholds, score_case, summarise
from claimsense.retrieval import load_clause_corpus


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m claimsense.evals", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--cases", type=Path, default=REPO_ROOT / "evals" / "cases.json")
    p.add_argument("--repeats", type=int, default=1, help="runs of the full suite; the worst one is gated")
    p.add_argument("--only", nargs="*", default=None, help="case IDs to run (development only; not a gate)")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--report", type=Path, default=REPO_ROOT / "reports" / "eval.json")
    return p.parse_args(argv)


async def _run_suite(cases: list[dict], settings: Settings, concurrency: int):
    retriever = load_clause_corpus(settings.clause_corpus_path)
    provider = AgentsSdkProvider(settings.model_id, retriever, settings.agent_timeout_s, settings.retrieval_top_k)
    limit = asyncio.Semaphore(concurrency)

    async def one(case: dict):
        async with limit:
            return score_case(await run_case(case, provider, settings))

    return await asyncio.gather(*(one(c) for c in cases))


def _print_report(report: SuiteReport) -> None:
    print(f"\n=== repeat {report.repeat} ===")
    for s in report.scores:
        mark = "PASS" if s.passed else "FAIL"
        print(
            f"{mark}  {s.case_id:7} expected {s.expected:9} got {s.actual:9} ({s.outcome_source or '-'})"
            + ("".join(f"\n        - {f}" for f in s.failures))
        )
    print("metrics:", json.dumps(report.metrics))


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is not set: no evaluation evidence can be produced. Gate FAILS closed.", file=sys.stderr)
        return 2

    settings = Settings.from_env()
    _, cases = load_cases(args.cases)
    if args.only:
        cases = [c for c in cases if c["id"] in set(args.only)]
    by_id = {c["id"]: c for c in cases}

    reports = []
    for repeat in range(1, args.repeats + 1):
        scores = asyncio.run(_run_suite(cases, settings, args.concurrency))
        report = summarise(repeat, list(scores), by_id, Thresholds())
        _print_report(report)
        reports.append(report)

    worst = min(reports, key=lambda r: (r.gate_passed, r.metrics["accuracy_holdout"], r.metrics["accuracy_all"]))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(
            {
                "model_id": settings.model_id,
                "prompt_version": settings.prompt_version,
                "cases_file": str(args.cases),
                "partial_run": bool(args.only),
                "worst_repeat": worst.repeat,
                "gate_passed": worst.gate_passed and not args.only,
                "repeats": [r.as_dict() for r in reports],
            },
            indent=2,
            default=str,
        )
    )

    if args.only:
        print("\nPartial run (--only): reported for development, never counts as a gate pass.")
        return 1
    print(
        f"\nGATE {'PASSED' if worst.gate_passed else 'FAILED'} (worst of {args.repeats} repeat(s): "
        f"repeat {worst.repeat})" + "".join(f"\n  - {f}" for f in worst.gate_failures)
    )
    print(f"report: {args.report}")
    return 0 if worst.gate_passed else 1


if __name__ == "__main__":
    sys.exit(main())
