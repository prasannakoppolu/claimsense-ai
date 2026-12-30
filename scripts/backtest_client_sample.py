#!/usr/bin/env python3
"""Backtest: run the co-pilot on every claim in the client sample and compare with the past status.

Runs the real decision pipeline in process (code rules, the three agents through the OpenAI
Agents SDK, citation checks, composition) over data/client_sample, each claim as its assigned
adjuster, and writes a claim-by-claim comparison with the status the client's own process gave it.

    python scripts/backtest_client_sample.py                       # writes docs/client-sample/backtest.md
    OPENAI_API_KEY=... python scripts/backtest_client_sample.py    # the same, with model verdicts

Without OPENAI_API_KEY the agents can't run, so every claim that needs model judgment shows the
labelled fallback (ESCALATE). The code rules (lapsed policy, section of cover not bought) decide
the same way either way. The report says which run it was.

The past status is never shown to the agents (src/claimsense/agents/context.py); it is read here,
after the decision, only to compare.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.api.app import build_default_service  # noqa: E402
from claimsense.config import Settings  # noqa: E402
from claimsense.data.client_csv import ASSUMPTIONS, read_client_dataset  # noqa: E402
from claimsense.domain.entitlement import Principal  # noqa: E402

DATA = ROOT / "data" / "client_sample"
PAST_TO_OUTCOME = {"Approved": "APPROVE", "Under Investigation": "REFER_SIU", "Escalated": "ESCALATE"}
BASIS_LABEL = {
    "model_verdict": "model verdict",
    "deterministic_rule": "code rule",
    "deterministic_fallback": "fallback (model unavailable)",
}


def compare(past: str, outcome: str, basis: str) -> str:
    expected = PAST_TO_OUTCOME.get(past)
    if expected is None:
        return "no past decision"
    if basis == "deterministic_fallback":
        return "not comparable (model unavailable)"
    return "agrees" if expected == outcome else "differs"


async def run(settings: Settings) -> list[dict]:
    service = build_default_service(settings)
    users = {u["user_id"]: u for u in json.loads((settings.data_dir / "users.json").read_text())}
    claims, _, _ = read_client_dataset(settings.data_dir)
    rows = []
    for claim in claims:
        u = users[claim.assigned_adjuster]
        principal = Principal(user_id=u["user_id"], role=u["role"], regions=frozenset(u["regions"]))
        d = await service.decide(principal, claim.claim_id, f"backtest-{claim.claim_id}")
        basis = d.basis.kind
        rows.append(
            {
                "claim_id": claim.claim_id,
                "adjuster": claim.assigned_adjuster,
                "incident_type": claim.incident_type,
                "past_status": claim.historical_status,
                "outcome": d.outcome,
                "basis": basis,
                "rule": d.basis.rule,
                "rule_clause_ids": list(getattr(d.basis, "rule_clause_ids", []) or []),
                "comparison": compare(claim.historical_status or "", d.outcome, basis),
                "policy_in_force": d.deterministic.policy_in_force,
                "cover_section_purchased": d.deterministic.cover_section_purchased,
                "net_payable_if_covered": str(d.deterministic.net_payable_if_covered),
                "injury": d.deterministic.injury_flag,
                "total_loss": d.deterministic.total_loss,
                "exceeds_authority": d.deterministic.exceeds_authority,
                "latency_ms": d.latency_ms,
            }
        )
    return rows


def findings(rows: list[dict]) -> list[str]:
    out = []
    lapsed_approved = [r for r in rows if r["past_status"] == "Approved" and not r["policy_in_force"]]
    if lapsed_approved:
        ids = ", ".join(r["claim_id"] for r in lapsed_approved)
        out.append(
            f"**{len(lapsed_approved)} claim(s) marked Approved were on policies not in force on the loss date** "
            f"({ids}). The co-pilot denies them under PM-1.2, decided in code. Worth checking whether these "
            "were paid."
        )
    no_cover = [r for r in rows if not r["cover_section_purchased"]]
    if no_cover:
        detail = ", ".join(
            f"{r['claim_id']} ({r['incident_type'].lower()}, {r['past_status'].lower()})" for r in no_cover
        )
        out.append(
            f"**{len(no_cover)} claim(s) are own-damage losses on liability-only policies**: {detail}. "
            "There is no collision or comprehensive cover to pay from, so the co-pilot denies them in code. "
            "Any injury on these belongs to a liability claim, outside this co-pilot's scope."
        )
    siu = [r for r in rows if r["past_status"] == "Under Investigation"]
    approved_siu = [r for r in siu if r["outcome"] == "APPROVE"]
    referred = [r for r in siu if r["outcome"] == "REFER_SIU"]
    out.append(
        f"Of {len(siu)} claims under investigation, the co-pilot approved **{len(approved_siu)}** and referred "
        f"{len(referred)} to SIU. A referral needs conflicting evidence the co-pilot can quote (SC-4), and the "
        "documents in this export are one-line descriptions, so even with the model a referral is unlikely: "
        "expect these to go to a person (ESCALATE) instead. Fuller document text would change that."
    )
    fallback = [r for r in rows if r["basis"] == "deterministic_fallback"]
    if fallback:
        out.append(
            f"{len(fallback)} claim(s) needed model judgment that was unavailable in this run and were routed to a "
            "person (labelled fallback). Re-run with OPENAI_API_KEY for model verdicts."
        )
    return out


def write_report(rows: list[dict], path: Path, model_available: bool, model_id: str) -> None:
    by_outcome = Counter(r["outcome"] for r in rows)
    by_basis = Counter(r["basis"] for r in rows)
    by_cmp = Counter(r["comparison"] for r in rows)
    lines = [
        "# Backtest: the co-pilot on the client sample",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `scripts/backtest_client_sample.py` over "
        f"`data/client_sample` ({len(rows)} claims, the client's made-up test data).",
        "",
        (
            f"**Model:** `{model_id}` available for this run."
            if model_available
            else "**Model: not available in this run** (no `OPENAI_API_KEY`). Code rules decided what they "
            "could; every claim that needed model judgment shows the labelled fallback, ESCALATE. Re-run with "
            "the key for model verdicts."
        ),
        "",
        "## Summary",
        "",
        "| | |",
        "|---|---|",
        f"| Co-pilot outcomes | {', '.join(f'{k} {v}' for k, v in sorted(by_outcome.items()))} |",
        f"| Decided by | {', '.join(f'{BASIS_LABEL[k]} {v}' for k, v in sorted(by_basis.items()))} |",
        f"| Against the past status | {', '.join(f'{k} {v}' for k, v in sorted(by_cmp.items()))} |",
        "",
        "## Findings",
        "",
        *[f"- {f}" for f in findings(rows)],
        "",
        "## Claim by claim",
        "",
        "Past status is the client's own. Every co-pilot outcome is a draft until the assigned adjuster confirms it.",
        "",
        "| Claim | Adjuster | Incident | Past status | Co-pilot | Decided by | Reason | Compared |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        reason = r["rule"] if r["basis"] != "deterministic_fallback" else "model judgment unavailable"
        lines.append(
            f"| {r['claim_id']} | {r['adjuster']} | {r['incident_type']} | {r['past_status']} | **{r['outcome']}** | "
            f"{BASIS_LABEL[r['basis']]} | {reason} | {r['comparison']} |"
        )
    lines += [
        "",
        "## How the export was read",
        "",
        "The loader is `src/claimsense/data/client_csv.py`. Where the files don't say something, it assumes:",
        "",
        *[f"- {a}" for a in ASSUMPTIONS],
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=DATA)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "client-sample" / "backtest.md")
    args = ap.parse_args()
    settings = replace(Settings.from_env(), data_dir=args.data_dir, data_access_url=None, audit_log_path=None)
    rows = asyncio.run(run(settings))
    model_available = bool(os.environ.get("OPENAI_API_KEY"))
    write_report(rows, args.out, model_available, settings.model_id)
    args.out.with_suffix(".json").write_text(json.dumps(rows, indent=2) + "\n")
    print(f"Backtest of {len(rows)} claims written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
