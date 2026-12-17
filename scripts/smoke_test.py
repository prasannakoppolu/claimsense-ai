#!/usr/bin/env python3
"""Smoke-test a running stack (e.g. after `docker compose up --wait`). Used in CI on every run.

Checks, against the real container over HTTP:
  1. /healthz answers
  2. no token                         -> 401 UNAUTHENTICATED
  3. wrong adjuster                   -> 403 with no claim data in the body
  4. lapsed policy, assigned adjuster -> DENY decided by a deterministic rule (no model call)
  5. normal claim, no OpenAI key      -> ESCALATE as a labelled deterministic fallback, facts still computed
  6. data access boundary answers, and refuses REST and MCP calls without tokens (401)

Usage: python scripts/smoke_test.py [--base-url http://localhost:8000] [--data-access-url http://localhost:8001]
Needs CLAIMSENSE_JWT_SECRET to match the server's.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.security.tokens import mint_user_token  # noqa: E402

DATA = ROOT / "data" / "synthetic"


def call(
    base: str, method: str, path: str, token: str | None = None, body: bytes | None = None, headers: dict | None = None
) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, method=method, data=body, headers=headers or {})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


def wait_healthy(base: str, seconds: int = 60) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if call(base, "GET", "/healthz")[0] == 200:
                return True
        except OSError:
            pass
        time.sleep(1)
    return False


def pick_claims() -> tuple[str, str, str]:
    """A lapsed-policy claim and a clean claim, both assigned to the same adjuster."""
    manifest = [json.loads(line) for line in (DATA / "manifest.jsonl").read_text().splitlines() if line]
    scenario = {row["claim_id"]: row["scenario"] for row in manifest}
    claims = [json.loads(line) for line in (DATA / "claims.jsonl").read_text().splitlines() if line]
    for adjuster in ("ADJ-101", "ADJ-202"):
        mine = [c for c in claims if c["assigned_adjuster"] == adjuster and not c["injury_reported"]]
        lapsed = next((c["claim_id"] for c in mine if scenario[c["claim_id"]] == "lapsed_policy"), None)
        clean = next((c["claim_id"] for c in mine if scenario[c["claim_id"]] == "clean_collision"), None)
        if lapsed and clean:
            return adjuster, lapsed, clean
    raise SystemExit("synthetic data has no adjuster with both a lapsed and a clean claim")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--data-access-url", default="http://localhost:8001")
    cli = ap.parse_args()
    base, boundary = cli.base_url.rstrip("/"), cli.data_access_url.rstrip("/")
    settings = Settings.from_env()
    users = {u["user_id"]: u for u in json.loads((DATA / "users.json").read_text())}

    def token(user_id: str) -> str:
        u = users[user_id]
        return mint_user_token(u["user_id"], u["role"], u["regions"], settings)

    owner, lapsed_claim, clean_claim = pick_claims()
    other = "ADJ-202" if owner == "ADJ-101" else "ADJ-101"
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        results.append((name, ok, detail))

    check("stack healthy", wait_healthy(base), f"{base}/healthz")

    status, body = call(base, "POST", f"/claims/{clean_claim}/decision")
    check("no token -> 401", status == 401 and body.get("code") == "UNAUTHENTICATED", f"{status} {body.get('code')}")

    status, body = call(base, "POST", f"/claims/{clean_claim}/decision", token(other))
    no_data = set(body) == {"code", "message", "correlation_id"} and clean_claim not in json.dumps(body)
    check(
        f"{other} on {owner}'s claim -> 403, no claim data", status == 403 and no_data, f"{status} keys={sorted(body)}"
    )

    status, body = call(base, "POST", f"/claims/{lapsed_claim}/decision", token(owner))
    basis = body.get("basis", {})
    check(
        f"lapsed policy {lapsed_claim} -> DENY by deterministic rule",
        status == 200
        and body.get("outcome") == "DENY"
        and basis.get("kind") == "deterministic_rule"
        and body.get("judgments") == []
        and basis.get("rule_clause_ids") == ["PM-1.2"],
        f"{status} {body.get('outcome')} {basis.get('kind')}",
    )

    status, body = call(base, "POST", f"/claims/{clean_claim}/decision", token(owner))
    basis = body.get("basis", {})
    check(
        f"{clean_claim} without model access -> labelled fallback",
        status == 200
        and body.get("outcome") == "ESCALATE"
        and basis.get("kind") == "deterministic_fallback"
        and body.get("outcome_source") == "deterministic_fallback"
        and bool(basis.get("fallback_reason"))
        and body.get("deterministic", {}).get("source") == "deterministic"
        and body.get("requires_adjuster_confirmation") is True,
        f"{status} {body.get('outcome')} {basis.get('kind')}: {str(basis.get('fallback_reason'))[:70]}",
    )

    check("data access boundary healthy", wait_healthy(boundary), f"{boundary}/healthz")
    status, body = call(boundary, "GET", f"/cms/claims/{clean_claim}")
    check("boundary REST without tokens -> 401", status == 401, f"{status} {body.get('code')}")
    mcp_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    status, _ = call(
        boundary,
        "POST",
        "/mcp",
        body=mcp_req,
        headers={"content-type": "application/json", "accept": "application/json, text/event-stream"},
    )
    check("boundary MCP without token -> 401", status == 401, f"{status}")

    width = max(len(name) for name, _, _ in results)
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} smoke checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
