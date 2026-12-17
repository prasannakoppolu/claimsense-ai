#!/usr/bin/env python3
"""Independently verify audit trails written by the services (no service code needs to be running).

For each JSONL file: checks the hash chain (nothing edited, inserted or deleted), that every
record carries user, action and resource, and prints counts by layer, action and result.

Usage: python scripts/verify_audit.py var/audit/*.jsonl [--correlation-id ID]
Exit code 1 if any chain is broken or any record is incomplete.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.data.audit import read_jsonl, verify_chain  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--correlation-id", help="print every record of one request, across all files")
    args = ap.parse_args()

    failed = False
    trace = []
    for path in args.files:
        records = read_jsonl(path)
        problems = verify_chain(records)
        incomplete = [r.audit_id for r in records if not (r.user_id and r.action and r.resource)]
        status = "INTACT" if not problems and not incomplete else "BROKEN"
        failed |= status == "BROKEN"
        counts = Counter((r.action, r.result) for r in records)
        print(f"{path}: {len(records)} records, chain {status}")
        for (action, result), n in sorted(counts.items()):
            print(f"    {action:<17} {result:<8} {n}")
        for p in problems + [f"record {i} missing user/action/resource" for i in incomplete]:
            print(f"    ! {p}")
        trace += [r for r in records if r.correlation_id == args.correlation_id]

    if args.correlation_id:
        print(f"\nRequest {args.correlation_id} across layers:")
        for r in sorted(trace, key=lambda r: r.ts):
            print(
                f"  {r.ts:%H:%M:%S.%f} {r.layer:<12} {r.user_id:<9} {r.action:<15} {r.resource:<20} {r.result}"
                + (f"  ({r.reason})" if r.reason else "")
            )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
