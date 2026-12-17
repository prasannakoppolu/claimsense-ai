#!/usr/bin/env python3
"""Two-user access test against the RUNNING stack, recorded as evidence (Milestone 4, item 4).

Two adjusters with the same role and region request a decision on the SAME claim:
    1. the assigned adjuster       -> expected 200 with the decision
    2. a different adjuster        -> expected 403 with no claim data
It also sends three requests without a valid token (missing, malformed, expired) -> 401.

Every request and response is recorded in full (tokens are shown only as a fingerprint),
together with the audit records each request left on BOTH layers (co-pilot API and data
access boundary), joined by correlation ID, and the result of verifying both hash chains.

Usage:
    python scripts/two_user_test.py --api-url http://localhost:8000 --audit-dir var/audit \
        --out docs/milestone-4/evidence
Exit code 1 if any expectation fails.
"""

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.data.audit import read_jsonl, verify_chain  # noqa: E402
from claimsense.security.tokens import mint_user_token  # noqa: E402

DATA = ROOT / "data" / "synthetic"


def fingerprint(token: str, label: str) -> str:
    return f"Bearer <{label}, sha256:{hashlib.sha256(token.encode()).hexdigest()[:12]}>"


def send(api: str, method: str, path: str, headers: dict, shown_headers: dict) -> dict:
    """Send one request; return the full exchange with secrets redacted."""
    req = urllib.request.Request(api + path, method=method, headers=headers)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status, body, ctype = resp.status, resp.read(), resp.headers.get("content-type")
    except urllib.error.HTTPError as err:
        status, body, ctype = err.code, err.read(), err.headers.get("content-type")
    return {
        "request": {"method": method, "url": api + path, "headers": shown_headers},
        "response": {
            "status": status,
            "headers": {"content-type": ctype},
            "body": json.loads(body) if body else None,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        },
    }


def pick_claim(owner: str) -> str:
    """A claim assigned to `owner` whose policy has lapsed: the decision is complete without a model key."""
    scenario = {
        json.loads(line)["claim_id"]: json.loads(line)["scenario"]
        for line in (DATA / "manifest.jsonl").read_text().splitlines()
        if line
    }
    for line in (DATA / "claims.jsonl").read_text().splitlines():
        claim = json.loads(line)
        if claim["assigned_adjuster"] == owner and scenario[claim["claim_id"]] == "lapsed_policy":
            return claim["claim_id"]
    raise SystemExit(f"no lapsed-policy claim assigned to {owner}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-url", default="http://localhost:8000")
    ap.add_argument("--owner", default="ADJ-101", help="the adjuster the claim is assigned to")
    ap.add_argument("--other", default="ADJ-202", help="a different adjuster, same role and region")
    ap.add_argument("--claim", help="claim ID (default: a lapsed-policy claim assigned to --owner)")
    ap.add_argument("--audit-dir", type=Path, default=ROOT / "var" / "audit")
    ap.add_argument("--out", type=Path, default=ROOT / "reports" / "two-user-test")
    args = ap.parse_args()

    settings = Settings.from_env()
    users = {u["user_id"]: u for u in json.loads((DATA / "users.json").read_text())}
    claim = args.claim or pick_claim(args.owner)
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = f"/claims/{claim}/decision"

    def user_headers(user_id: str, cid: str) -> tuple[dict, dict]:
        u = users[user_id]
        token = mint_user_token(u["user_id"], u["role"], u["regions"], settings)
        real = {"Authorization": f"Bearer {token}", "X-Correlation-Id": cid}
        return real, {"Authorization": fingerprint(token, f"{user_id} {u['role']} token"), "X-Correlation-Id": cid}

    # --- the two-user test --------------------------------------------------------------
    exchanges: dict[str, dict] = {}
    for label, user in (("request_1_assigned_adjuster", args.owner), ("request_2_other_adjuster", args.other)):
        cid = f"two-user-{run}-{user}"
        real, shown = user_headers(user, cid)
        exchanges[label] = {"user": user, "correlation_id": cid, **send(args.api_url, "POST", path, real, shown)}

    # --- requests without a valid token -------------------------------------------------
    expired = mint_user_token(args.owner, "ADJUSTER", ["CENTRAL"], settings, ttl_minutes=-5)
    invalid_cases = {
        "no_token": ({}, {}),
        "malformed_token": ({"Authorization": "Bearer not-a-jwt"}, {"Authorization": "Bearer not-a-jwt"}),
        "expired_token": (
            {"Authorization": f"Bearer {expired}"},
            {"Authorization": fingerprint(expired, f"{args.owner} token, expired")},
        ),
    }
    no_token: dict[str, dict] = {}
    for label, (real, shown) in invalid_cases.items():
        cid = f"two-user-{run}-{label}"
        no_token[label] = {
            "correlation_id": cid,
            **send(args.api_url, "POST", path, real | {"X-Correlation-Id": cid}, shown | {"X-Correlation-Id": cid}),
        }

    # --- audit trail, both layers ---------------------------------------------------------
    wanted = {x["correlation_id"] for x in (*exchanges.values(), *no_token.values())}
    audit: dict[str, list] = {}
    chains: dict[str, str] = {}
    for file in sorted(args.audit_dir.glob("*.jsonl")) if args.audit_dir.exists() else []:
        records = read_jsonl(file)
        problems = verify_chain(records)
        chains[file.name] = "INTACT" if not problems else "BROKEN: " + "; ".join(problems[:3])
        for r in records:
            if r.correlation_id in wanted:
                audit.setdefault(r.correlation_id, []).append(r.model_dump(mode="json"))
    for recs in audit.values():
        recs.sort(key=lambda r: r["ts"])  # time order across both layers

    # --- expectations -------------------------------------------------------------------
    r1, r2 = exchanges["request_1_assigned_adjuster"], exchanges["request_2_other_adjuster"]
    a1, a2 = audit.get(r1["correlation_id"], []), audit.get(r2["correlation_id"], [])
    checks = [
        (
            "assigned adjuster gets 200 with the decision",
            r1["response"]["status"] == 200 and (r1["response"]["body"] or {}).get("claim_id") == claim,
        ),
        (
            "other adjuster gets 403",
            r2["response"]["status"] == 403 and (r2["response"]["body"] or {}).get("code") == "FORBIDDEN",
        ),
        ("403 body carries no claim data", set(r2["response"]["body"] or {}) == {"code", "message", "correlation_id"}),
        *[(f"{label} -> 401", x["response"]["status"] == 401) for label, x in no_token.items()],
        (
            "audit: co-pilot GRANTED for assigned adjuster",
            any(
                r["layer"] == "copilot-api"
                and r["action"] == "GET_DECISION"
                and r["result"] == "GRANTED"
                and r["user_id"] == args.owner
                and r["resource"] == claim
                for r in a1
            ),
        ),
        (
            "audit: co-pilot DENIED for other adjuster",
            any(
                r["layer"] == "copilot-api"
                and r["action"] == "GET_DECISION"
                and r["result"] == "DENIED"
                and r["user_id"] == args.other
                and r["resource"] == claim
                for r in a2
            ),
        ),
        (
            "audit: boundary DENIED the other adjuster too",
            any(r["layer"] == "data-access" and r["result"] == "DENIED" and r["user_id"] == args.other for r in a2),
        ),
        (
            "audit: every no-token request recorded",
            all(
                any(
                    r["action"] == "AUTHENTICATE" and r["result"] == "DENIED"
                    for r in audit.get(x["correlation_id"], [])
                )
                for x in no_token.values()
            ),
        ),
        ("audit: both hash chains intact", len(chains) == 2 and all(v == "INTACT" for v in chains.values())),
    ]

    evidence = {
        "test": "Milestone 4 two-user access test",
        "run_at": run,
        "api_url": args.api_url,
        "claim_id": claim,
        "users": {args.owner: "assigned adjuster", args.other: "different adjuster, same role and region"},
        "two_user_test": exchanges,
        "requests_without_valid_token": no_token,
        "audit_records_by_correlation_id": audit,
        "audit_chain_verification": chains,
        "checks": [{"check": name, "passed": ok} for name, ok in checks],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "two-user-test.json").write_text(json.dumps(evidence, indent=2) + "\n")
    (args.out / "two-user-test.md").write_text(render_markdown(evidence))

    width = max(len(n) for n, _ in checks)
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}")
    print(f"\nEvidence written to {args.out}/two-user-test.{{json,md}}")
    return 0 if all(ok for _, ok in checks) else 1


def _block(obj: object) -> str:
    return "```json\n" + json.dumps(obj, indent=2) + "\n```\n"


def _summary(audit: list[dict]) -> str:
    rows = [
        "| Time (UTC) | Layer | User | Caller | Action | Resource | Result | Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in audit:
        rows.append(
            f"| {r['ts'][11:23]} | {r['layer']} | {r['user_id']} | {r['caller'] or ''} | {r['action']} | "
            f"{r['resource']} | {r['result']} | {r['reason'] or ''} |"
        )
    return "\n".join(rows) + "\n"


def render_markdown(e: dict) -> str:
    out = [
        "# Two-user access test (recorded)\n",
        f"- **Run at:** {e['run_at']} against `{e['api_url']}`",
        f"- **Claim:** `{e['claim_id']}`",
        *[f"- **{u}:** {role}" for u, role in e["users"].items()],
        "",
        "Generated by `scripts/two_user_test.py` against the running stack. Tokens are shown only as a "
        "fingerprint. Raw evidence: `two-user-test.json`.\n",
        "## Checks\n",
        "| Check | Result |",
        "|---|---|",
        *[f"| {c['check']} | {'✅ PASS' if c['passed'] else '❌ FAIL'} |" for c in e["checks"]],
        "",
    ]
    for title, key in (
        ("Request 1: assigned adjuster", "request_1_assigned_adjuster"),
        ("Request 2: different adjuster, same claim", "request_2_other_adjuster"),
    ):
        x = e["two_user_test"][key]
        body = x["response"]["body"]
        shown = body
        if isinstance(body, dict) and "deterministic" in body:  # keep the transcript readable
            shown = {
                k: body[k]
                for k in (
                    "claim_id",
                    "requested_by",
                    "outcome",
                    "outcome_source",
                    "basis",
                    "status",
                    "requires_adjuster_confirmation",
                    "draft_id",
                )
                if k in body
            }
            shown["_note"] = "trimmed for readability; full response body in two-user-test.json"
        out += [
            f"## {title}\n",
            "**Request**\n",
            _block(x["request"]),
            f"**Response:** HTTP {x['response']['status']}\n",
            _block(shown),
            "**Audit records for this request (both layers)**\n",
            _summary(e["audit_records_by_correlation_id"].get(x["correlation_id"], [])),
            "",
        ]
    out += ["## Requests without a valid token\n", "| Case | Status | Response body | Audit |", "|---|---|---|---|"]
    for label, x in e["requests_without_valid_token"].items():
        recs = e["audit_records_by_correlation_id"].get(x["correlation_id"], [])
        rec = "; ".join(f"{r['layer']} {r['action']} {r['result']}: {r['reason']}" for r in recs)
        out.append(f"| {label} | {x['response']['status']} | `{json.dumps(x['response']['body'])}` | {rec} |")
    out += [
        "",
        "## Audit chain verification\n",
        "| File | Result |",
        "|---|---|",
        *[f"| `{f}` | {v} |" for f, v in e["audit_chain_verification"].items()],
        "",
    ]
    return "\n".join(out)


if __name__ == "__main__":
    sys.exit(main())
