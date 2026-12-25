#!/usr/bin/env python3
"""Runbook §4: update the policy corpus (a new policy wording version).

Checks a new wording export before it is installed:
  1. it matches the WordingExport contract (clause IDs, text, wording version);
  2. it is a NEW wording version (versions are immutable once installed);
  3. no clause that code or the evaluation suite depends on was removed
     (the composer's rule clauses, and every must_cite_clauses in evals/cases.json);
  4. every clause is in the top 3 results when searching for its own ID (retrieval sanity).
Prints the clause diff. With --install it keeps the current file as <name>.previous.json
(for rollback) and writes the new one. Re-run the evaluation gate afterwards (runbook §4).

Usage:
    python scripts/update_corpus.py new-wording.json            # check only
    python scripts/update_corpus.py new-wording.json --install  # check, back up, install
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pydantic import ValidationError  # noqa: E402

from claimsense.contracts.pas import WordingExport  # noqa: E402
from claimsense.pipeline.compose import RULE_CLAUSE_IDS  # noqa: E402
from claimsense.retrieval import ClauseRetriever  # noqa: E402

CURRENT = ROOT / "evals" / "fixtures" / "policy_clauses.json"
CASES = ROOT / "evals" / "cases.json"


def check(new_path: Path, current_path: Path = CURRENT, cases_path: Path = CASES) -> tuple[list[str], dict]:
    """Return (problems, diff). No problems means the new wording is safe to install."""
    try:
        new = WordingExport.model_validate_json(new_path.read_text())
    except (ValidationError, ValueError) as exc:
        return [f"not a valid wording export: {exc}".splitlines()[0]], {}
    current = WordingExport.model_validate_json(current_path.read_text())
    old_ids = {c.clause_id: c.text for c in current.clauses}
    new_ids = {c.clause_id: c.text for c in new.clauses}
    diff = {
        "from_version": current.wording_version,
        "to_version": new.wording_version,
        "added": sorted(set(new_ids) - set(old_ids)),
        "removed": sorted(set(old_ids) - set(new_ids)),
        "changed": sorted(i for i in set(old_ids) & set(new_ids) if old_ids[i] != new_ids[i]),
    }
    problems = []
    if new.wording_version == current.wording_version:
        problems.append(f"wording version {new.wording_version} is already installed; issue a new version")
    if any(c.wording_version != new.wording_version for c in new.clauses):
        problems.append("every clause must carry the export's wording_version")
    used_by_cases = {
        c for case in json.loads(cases_path.read_text())["cases"] for c in case["expected"].get("must_cite_clauses", [])
    }
    for clause_id in diff["removed"]:
        users = [
            name
            for name, ids in (("decision rules", RULE_CLAUSE_IDS), ("evaluation cases", used_by_cases))
            if clause_id in ids
        ]
        if users:
            problems.append(f"clause {clause_id} was removed but is used by {' and '.join(users)}")
    retriever = ClauseRetriever(new.clauses)
    for clause in new.clauses:
        # top 3, not top 1: other clauses may legitimately mention this ID (END-PD cites PM-2.1 and PM-2.2)
        hits = retriever.search(clause.clause_id, top_k=3)
        if clause.clause_id not in {h.clause_id for h in hits}:
            problems.append(f"clause {clause.clause_id} is not found by searching for its own ID")
    return problems, diff


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("new_wording", type=Path)
    ap.add_argument("--current", type=Path, default=CURRENT)
    ap.add_argument("--install", action="store_true")
    args = ap.parse_args()

    problems, diff = check(args.new_wording, args.current)
    if diff:
        print(
            f"{diff['from_version']} -> {diff['to_version']}: added {diff['added'] or '-'}, "
            f"changed {diff['changed'] or '-'}, removed {diff['removed'] or '-'}"
        )
    if problems:
        print("REFUSED:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("OK: safe to install.")
    if args.install:
        backup = args.current.with_suffix(".previous.json")
        shutil.copy2(args.current, backup)
        shutil.copy2(args.new_wording, args.current)
        print(f"Installed. Previous wording kept at {backup} (rollback: copy it back).")
        print("Next: run the evaluation gate (python -m claimsense.evals --repeats 3) before deploying.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
