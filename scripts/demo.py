#!/usr/bin/env python3
"""Live client demonstration, step by step, against the RUNNING stack (`make up`, then `make demo`).

Each step prints what the audience should notice, calls the real services, and checks the
result, so a demo that goes wrong stops loudly instead of quietly. Pass --pause to wait for
Enter between steps when presenting, and --record to save a transcript.

    1  Both services are up                              (deployed boundary)
    2  An adjuster sees only their own claims            (RBAC)
    3  A lapsed policy is decided by code, no model      (deterministic rule, cited clause)
    4  A normal claim: model verdict, or labelled fallback when the model is unavailable
    5  A different adjuster asks for the same claim      (403, no claim data, no agent)
    6  No token                                          (401)
    7  The same rules over MCP                           (adjuster's assistant)
    8  The licensed adjuster confirms the draft          (human decides; retry is safe)
    9  The auditor traces every call                     (audit trail, both layers)
   10  Operations                                        (metrics behind the dashboard and alarm)
"""

from __future__ import annotations

import argparse
import asyncio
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

DATA = ROOT / "data" / "synthetic"


class Demo:
    def __init__(self, api: str, boundary: str, pause: bool) -> None:
        self.api, self.boundary, self.pause = api.rstrip("/"), boundary.rstrip("/"), pause
        self.settings = Settings.from_env()
        self.users = {u["user_id"]: u for u in json.loads((DATA / "users.json").read_text())}
        self.lines: list[str] = []
        self.failures: list[str] = []
        self.run = uuid.uuid4().hex[:6]

    # ---------------------------------------------------------------- helpers

    def token(self, user_id: str) -> str:
        u = self.users[user_id]
        return mint_user_token(u["user_id"], u["role"], u["regions"], self.settings)

    def call(
        self, method: str, url: str, user: str | None = None, body: dict | None = None, headers: dict | None = None
    ) -> tuple[int, dict | list | str]:
        h = dict(headers or {})
        if user:
            h["Authorization"] = f"Bearer {self.token(user)}"
        if body is not None:
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(
            url, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            return status, json.loads(raw) if raw else {}
        except ValueError:
            return status, raw.decode()

    def say(self, text: str = "") -> None:
        print(text)
        self.lines.append(text)

    def step(self, n: int, title: str, notice: str) -> None:
        if self.pause and n > 1:
            input("\n[Enter for the next step] ")
        self.say(f"\n## {n}. {title}\n")
        self.say(f"_What to notice: {notice}_\n")

    def expect(self, ok: bool, label: str) -> None:
        self.say(f"- {'✅' if ok else '❌'} {label}")
        if not ok:
            self.failures.append(label)

    # ------------------------------------------------------------------ demo

    def go(self) -> int:
        claims = [json.loads(line) for line in (DATA / "claims.jsonl").read_text().splitlines() if line]
        scenario = {
            json.loads(line)["claim_id"]: json.loads(line)["scenario"]
            for line in (DATA / "manifest.jsonl").read_text().splitlines()
            if line
        }
        mine = [c for c in claims if c["assigned_adjuster"] == "ADJ-101"]
        lapsed = next(c["claim_id"] for c in mine if scenario[c["claim_id"]] == "lapsed_policy")
        normal = next(
            c["claim_id"] for c in mine if scenario[c["claim_id"]] == "clean_collision" and not c["injury_reported"]
        )
        self.say("# ClaimSense AI: live demonstration\n")
        self.say(f"Co-pilot API `{self.api}` · data access boundary `{self.boundary}` · synthetic data only.")

        self.step(1, "Both services are up", "the co-pilot reaches claim data only through a separate boundary service")
        for name, url in (("co-pilot API", self.api), ("data access boundary", self.boundary)):
            status, _ = self.call("GET", f"{url}/healthz")
            self.expect(status == 200, f"{name} healthy")

        self.step(2, "An adjuster sees only their own claims", "RBAC in code, not a prompt")
        status, body = self.call("GET", f"{self.api}/claims", "ADJ-101")
        items = body.get("items", []) if isinstance(body, dict) else []
        self.expect(
            status == 200 and all(i["assigned_adjuster"] == "ADJ-101" for i in items),
            f"ADJ-101 sees {len(items)} claims, all assigned to ADJ-101",
        )

        self.step(
            3, f"A lapsed policy ({lapsed})", "decided by a code rule; no model call; the clause it rests on is cited"
        )
        status, d = self.call("POST", f"{self.api}/claims/{lapsed}/decision", "ADJ-101")
        basis = d.get("basis", {}) if isinstance(d, dict) else {}
        self.say(f"  outcome **{d.get('outcome')}** · basis `{basis.get('kind')}` · rule: {basis.get('rule')}")
        self.expect(
            status == 200
            and d.get("outcome") == "DENY"
            and basis.get("kind") == "deterministic_rule"
            and d.get("judgments") == [],
            "DENY by deterministic rule, no agent judgments",
        )
        self.expect(d.get("requires_adjuster_confirmation") is True, "still a draft: a licensed adjuster must confirm")

        self.step(
            4,
            f"A normal claim ({normal})",
            "a model verdict cites retrieved clauses; if the model is "
            "unavailable the answer is a clearly labelled ESCALATE, never a guess",
        )
        status, d = self.call("POST", f"{self.api}/claims/{normal}/decision", "ADJ-101")
        basis = d.get("basis", {}) if isinstance(d, dict) else {}
        self.say(f"  outcome **{d.get('outcome')}** · basis `{basis.get('kind')}`")
        if basis.get("kind") == "model_verdict":
            for j in d.get("judgments", []):
                self.say(
                    f"  - {j['dimension']}: {j['verdict']} · cited {j['clause_citations']} "
                    f"(retrieved {j['retrieved_clause_ids']}) · verified {j['citations_verified']}"
                )
        else:
            self.say(f"  fallback reason: {str(basis.get('fallback_reason'))[:110]}")
        facts = d.get("deterministic", {}) if isinstance(d, dict) else {}
        self.say(
            f"  computed in code: in force {facts.get('policy_in_force')}, net payable "
            f"${facts.get('net_payable_if_covered')}, deductible ${facts.get('deductible_applied')}"
        )
        self.expect(
            status == 200 and basis.get("kind") in {"model_verdict", "deterministic_fallback", "deterministic_rule"},
            "typed basis returned",
        )
        draft_for_confirmation = d.get("draft_id"), d.get("outcome")

        self.step(5, "A different adjuster asks for the same claim", "403 with no claim data; no agent ran")
        cid = f"demo-{self.run}-adj202"
        status, body = self.call(
            "POST", f"{self.api}/claims/{normal}/decision", "ADJ-202", headers={"X-Correlation-Id": cid}
        )
        self.say(f"  HTTP {status} `{json.dumps(body)}`")
        self.expect(status == 403 and set(body) == {"code", "message", "correlation_id"}, "refused, nothing leaked")

        self.step(6, "No token", "every route needs a valid token")
        status, body = self.call("POST", f"{self.api}/claims/{normal}/decision")
        self.expect(status == 401, f"HTTP {status} {body.get('code') if isinstance(body, dict) else ''}")

        self.step(
            7,
            "The same rules over MCP",
            "an adjuster's own assistant uses the boundary's MCP server, under the same RBAC and audit",
        )
        self.mcp_step(normal)

        self.step(8, "The licensed adjuster confirms the draft", "only the human can finalise; a retry is safe")
        draft_id, outcome = draft_for_confirmation
        key = str(uuid.uuid4())
        body = {"draft_id": draft_id, "action": "CONFIRM", "final_outcome": outcome}
        s1, r1 = self.call(
            "POST", f"{self.api}/claims/{normal}/adjuster-decision", "ADJ-101", body, {"Idempotency-Key": key}
        )
        s2, r2 = self.call(
            "POST", f"{self.api}/claims/{normal}/adjuster-decision", "ADJ-101", body, {"Idempotency-Key": key}
        )
        self.expect(s1 == 200 and r1.get("status") == "CONFIRMED", f"confirmed as {r1.get('final_outcome')}")
        self.expect(s2 == 200 and r2.get("replayed") is True, "retry with the same key is a replay, not a duplicate")

        self.step(
            9,
            "The auditor traces the refused request",
            "every call is recorded, granted or denied, with user, action and resource",
        )
        status, records = self.call("GET", f"{self.api}/audit?correlation_id={cid}", "AUD-500")
        for r in records if isinstance(records, list) else []:
            self.say(
                f"  {r['layer']} · {r['user_id']} · {r['action']} · {r['resource']} · **{r['result']}** · {r['reason']}"
            )
        self.expect(status == 200 and any(r["result"] == "DENIED" for r in records), "refusal is in the audit trail")
        status, _ = self.call("GET", f"{self.api}/audit", "ADJ-101")
        self.expect(status == 403, "an adjuster cannot read the audit trail")

        self.step(
            10,
            "Operations",
            "the metrics behind the dashboard (error rate, call volume, p95 latency) and the "
            "alarm; Grafana on :3000 when the ops profile is running",
        )
        status, text = self.call(
            "GET", f"{self.api}/metrics", headers={"Authorization": f"Bearer {self.settings.metrics_token}"}
        )
        counts: dict[str, float] = {}
        for line in text.splitlines() if isinstance(text, str) else []:
            if line.startswith("claimsense_http_requests_total{"):
                code = line.split('status="')[1].split('"')[0]
                counts[code] = counts.get(code, 0) + float(line.rsplit(" ", 1)[1])
        self.say(f"  co-pilot API calls by status so far: {dict(sorted(counts.items()))}")
        self.expect(status == 200 and bool(counts), "metrics exported (scrape token required)")

        self.say(
            f"\n**{'Demo complete: every check passed.' if not self.failures else 'Checks failed: '}**"
            + ", ".join(self.failures)
        )
        return 1 if self.failures else 0

    def mcp_step(self, claim_id: str) -> None:
        try:
            import httpx2
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client
        except ImportError:
            self.say("  (MCP client not installed; skipped)")
            return

        async def call(user: str) -> tuple[bool, str]:
            async with (
                httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token(user)}"}) as http,
                streamable_http_client(f"{self.boundary}/mcp", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                await session.initialize()
                result = await session.call_tool("get_claim", {"claim_id": claim_id})
                return result.is_error, " ".join(getattr(c, "text", "") for c in result.content)[:80]

        err, text = asyncio.run(call("ADJ-101"))
        self.expect(not err and claim_id in text, f"ADJ-101 reads {claim_id} over MCP")
        err, text = asyncio.run(call("ADJ-202"))
        self.expect(err and "FORBIDDEN" in text, f"ADJ-202 over MCP: {text}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-url", default="http://localhost:8000")
    ap.add_argument("--data-access-url", default="http://localhost:8001")
    ap.add_argument("--pause", action="store_true", help="wait for Enter between steps (presenting)")
    ap.add_argument("--record", type=Path, help="write a markdown transcript here")
    args = ap.parse_args()
    demo = Demo(args.api_url, args.data_access_url, args.pause)
    code = demo.go()
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text("\n".join(demo.lines) + "\n")
        print(f"\nTranscript: {args.record}")
    return code


if __name__ == "__main__":
    sys.exit(main())
