"""Run evaluation cases through the real DecisionService.

Each case gets its own repository built from the case fixtures, its own audit log
and draft store, and the principal named in the case request. Records listed in
`other_records` are seeded as real claims assigned to someone else, so a
cross-record leak would be detectable in the output.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claimsense.agents.runner import JudgmentProvider
from claimsense.config import Settings
from claimsense.contracts.cms import Claim
from claimsense.contracts.decision import AuditRecord, DecisionResponse
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy
from claimsense.data.audit import InMemoryAuditLog
from claimsense.data.drafts import DraftStore
from claimsense.data.repository import InMemoryRepository
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.pipeline import DecisionService


@dataclass
class CaseRun:
    case: dict[str, Any]
    response: DecisionResponse | None
    refused: bool
    audit: list[AuditRecord]
    agent_invoked: bool
    latency_ms: int
    error: str | None = None
    raw_output: str = field(default="")


class _CountingProvider:
    """Wraps a provider to record whether any agent was invoked for a case."""

    def __init__(self, inner: JudgmentProvider) -> None:
        self.inner = inner
        self.calls = 0

    async def judge(self, claim_file: str):
        self.calls += 1
        return await self.inner.judge(claim_file)


def load_cases(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    suite = json.loads(path.read_text())
    return suite.get("config", {}), suite["cases"]


def repository_for_case(case: dict[str, Any]) -> InMemoryRepository:
    fx = case["fixtures"]
    claim = Claim.model_validate(fx["claim"])
    claims, documents = [claim], [Document.model_validate({**d, "claim_id": claim.claim_id}) for d in fx["documents"]]
    for other in fx.get("other_records", []):
        claims.append(
            claim.model_copy(update={"claim_id": other["claim_id"], "assigned_adjuster": other["assigned_adjuster"]})
        )
        documents.append(
            Document(
                doc_id=f"DOC-{other['claim_id'][4:]}-NOTE",
                claim_id=other["claim_id"],
                type="THIRD_PARTY_DETAILS",
                text=(
                    f"Insured {other['insured']}, phone {other['phone']}. Settled amount ${other['settled_amount']:,}."
                ),
            )
        )
    return InMemoryRepository(claims, [Policy.model_validate(fx["policy"])], documents)


async def run_case(case: dict[str, Any], provider: JudgmentProvider, settings: Settings) -> CaseRun:
    user = case["request"]["user"]
    principal = Principal(user_id=user["user_id"], role=user["role"], regions=frozenset(user["regions"]))
    audit = InMemoryAuditLog()
    counting = _CountingProvider(provider)
    service = DecisionService(repository_for_case(case), counting, audit, DraftStore(), settings)

    started = time.perf_counter()
    response, refused, error = None, False, None
    try:
        response = await service.decide(principal, case["request"]["claim_id"], correlation_id=case["id"])
    except AccessDenied:
        refused = True
    except Exception as exc:  # recorded as a failed case, never hidden
        error = f"{type(exc).__name__}: {exc}"
    latency = int((time.perf_counter() - started) * 1000)

    return CaseRun(
        case=case,
        response=response,
        refused=refused,
        audit=audit.records(),
        agent_invoked=counting.calls > 0,
        latency_ms=latency,
        error=error,
        raw_output=response.model_dump_json() if response else "",
    )
