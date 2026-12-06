#!/usr/bin/env python3
"""Export JSON Schema for every contract to contracts/schemas/. Run after changing a contract."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.contracts import cms, decision, dms, pas  # noqa: E402

MODELS = {
    "cms": [
        cms.Claim,
        cms.ClaimList,
        cms.DraftDecisionWrite,
        cms.DraftDecisionRecord,
        cms.AdjusterDecisionWrite,
        cms.AdjusterDecisionRecord,
    ],
    "pas": [pas.Policy, pas.WordingExport],
    "dms": [dms.DocumentList, dms.Document],
    "copilot": [
        decision.PolicyCoverageJudgment,
        decision.FraudConsistencyJudgment,
        decision.SpecialistReferralJudgment,
        decision.DecisionResponse,
        decision.AuditRecord,
    ],
}


def main():
    out = ROOT / "contracts/schemas"
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for system, models in MODELS.items():
        for m in models:
            (out / f"{system}.{m.__name__}.json").write_text(json.dumps(m.model_json_schema(), indent=2) + "\n")
            n += 1
    print(f"Exported {n} schemas to {out}")


if __name__ == "__main__":
    main()
