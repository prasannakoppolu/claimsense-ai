#!/usr/bin/env python3
"""Runbook §3: escalate a flagged claim manually.

For when a licensed adjuster decides a claim must go to a specialist or to the Special
Investigations Unit regardless of the co-pilot's draft (or when the model is unavailable and
every draft is a fallback). It records an OVERRIDE through the normal API, so it goes through
the same authentication, RBAC (only the assigned adjuster may do it) and audit trail as
everything else. There is no back door.

Steps it performs, as the adjuster:
  1. POST /claims/{id}/decision           -> latest draft (draft_id)
  2. POST /claims/{id}/adjuster-decision  -> OVERRIDE to ESCALATE or REFER_SIU, with the reason

Usage:
    python scripts/escalate_claim.py --claim CLM-3001 --to REFER_SIU \
        --reason "Photos predate the loss; refer to SIU" --as-user ADJ-101
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.security.tokens import mint_user_token  # noqa: E402


def call(url: str, token: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url,
        method="POST",
        data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claim", required=True)
    ap.add_argument("--to", required=True, choices=["ESCALATE", "REFER_SIU"])
    ap.add_argument("--reason", required=True, help="why; stored with the decision and in the audit trail")
    ap.add_argument("--as-user", default="ADJ-101", help="the assigned licensed adjuster (dev token)")
    ap.add_argument("--api-url", default="http://localhost:8000")
    args = ap.parse_args()

    users = {u["user_id"]: u for u in json.loads((ROOT / "data/synthetic/users.json").read_text())}
    u = users[args.as_user]
    token = mint_user_token(u["user_id"], u["role"], u["regions"], Settings.from_env())

    status, draft = call(f"{args.api_url}/claims/{args.claim}/decision", token)
    if status != 200:
        print(f"could not get the draft: HTTP {status} {draft}", file=sys.stderr)
        return 1
    print(f"draft {draft['draft_id']}: co-pilot said {draft['outcome']} ({draft['outcome_source']})")

    key = str(uuid.uuid4())
    status, record = call(
        f"{args.api_url}/claims/{args.claim}/adjuster-decision",
        token,
        {"draft_id": draft["draft_id"], "action": "OVERRIDE", "final_outcome": args.to, "override_reason": args.reason},
        {"Idempotency-Key": key},
    )
    if status != 200:
        print(f"override refused: HTTP {status} {record}", file=sys.stderr)
        return 1
    print(f"{args.claim} {record['status']} as {record['final_outcome']} by {args.as_user} (Idempotency-Key {key})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
