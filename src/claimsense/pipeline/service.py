"""DecisionService: the end-to-end first-decision pipeline for one claim.

1. Entitlement (code)      - before any data is loaded for the caller or any agent exists
2. Audit                   - every call, granted or denied
3. Load claim file (code)  - this claim's policy and documents only
4. Deterministic facts     - dates, money, thresholds, injection detector
5. Judgments (model)       - three agents in parallel, skipped when the policy is not in force
6. Verification (code)     - citations checked against retrieval log and document text
7. Composition (code)      - ADR-003 precedence
8. Draft write (code)      - idempotent on run_id; never final
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import uuid4

from claimsense.agents.context import render_claim_file
from claimsense.agents.runner import JudgmentProvider, Judgments
from claimsense.config import Settings
from claimsense.contracts.cms import Claim, DecisionCitation, DraftDecisionWrite
from claimsense.contracts.decision import (
    AttributedJudgment,
    ConsistencyJudgment,
    CoverageJudgment,
    DecisionResponse,
    DeterministicFacts,
    ExposureJudgment,
)
from claimsense.data.audit import AuditLog
from claimsense.data.drafts import DraftStore
from claimsense.data.repository import ClaimsRepository
from claimsense.domain.entitlement import AccessDenied, Principal, is_entitled, require_entitlement
from claimsense.domain.facts import compute_facts
from claimsense.pipeline.compose import ComposerInput, Composition, compose
from claimsense.pipeline.verify import (
    EvidenceChecker,
    VerifiedJudgment,
    verify_consistency,
    verify_coverage,
    verify_exposure,
)


class DecisionService:
    def __init__(
        self,
        repository: ClaimsRepository,
        provider: JudgmentProvider,
        audit: AuditLog,
        drafts: DraftStore,
        settings: Settings,
    ) -> None:
        self._repo = repository
        self._provider = provider
        self._audit = audit
        self._drafts = drafts
        self._settings = settings

    @property
    def audit(self) -> AuditLog:
        return self._audit

    # ------------------------------------------------------------------ queries

    def list_claims(self, principal: Principal, correlation_id: str) -> list[Claim]:
        claims = [c for c in self._repo.list_claims() if is_entitled(principal, c)]
        self._audit.record(
            user_id=principal.user_id,
            action="LIST_CLAIMS",
            resource="claims",
            result="GRANTED",
            correlation_id=correlation_id,
        )
        return claims

    # ----------------------------------------------------------------- decision

    async def decide(self, principal: Principal, claim_id: str, correlation_id: str) -> DecisionResponse:
        started = time.perf_counter()
        run_id = uuid4()

        try:
            claim = require_entitlement(principal, self._repo.get_claim(claim_id))
        except AccessDenied as denied:
            self._audit.record(
                user_id=principal.user_id,
                action="GET_DECISION",
                resource=claim_id,
                result="DENIED",
                reason=denied.reason,
                correlation_id=correlation_id,
            )
            raise
        self._audit.record(
            user_id=principal.user_id,
            action="GET_DECISION",
            resource=claim_id,
            result="GRANTED",
            correlation_id=correlation_id,
            run_id=run_id,
        )

        policy = self._repo.get_policy(claim.policy_id)
        if policy is None:
            raise LookupError(f"policy {claim.policy_id} for {claim_id} not found")
        documents = self._repo.documents_for_claim(claim_id)
        facts = compute_facts(claim, policy, documents, self._settings)

        verified: dict[str, VerifiedJudgment] = {}
        failures: list[str] = []
        if facts.policy_in_force:  # a lapsed policy is decided in code; no model call is made
            judgments = await self._provider.judge(render_claim_file(claim, policy, documents, facts))
            verified, failures = self._verify(judgments, documents)

        composition = compose(
            ComposerInput(
                facts=facts,
                coverage=verified.get("coverage"),
                consistency=verified.get("consistency"),
                exposure=verified.get("exposure"),
                agent_failures=failures,
            )
        )

        attributed = [self._attribute(v) for v in verified.values()]
        summary = build_summary(composition, facts, verified)
        draft = self._drafts.put(
            str(run_id),
            DraftDecisionWrite(
                claim_id=claim_id,
                run_id=run_id,
                outcome=composition.outcome,
                outcome_source=composition.source,
                reasoning_summary=summary,
                citations=_citations(verified, composition),
                net_payable_if_covered=facts.net_payable_if_covered,
                model_id=self._settings.model_id if verified else None,  # None when no model was consulted
                prompt_version=self._settings.prompt_version,
                created_at=datetime.now(UTC),
            ),
        )

        return DecisionResponse(
            claim_id=claim_id,
            run_id=run_id,
            requested_by=principal.user_id,
            outcome=composition.outcome,
            outcome_source=composition.source,
            fallback_reason=composition.fallback_reason,
            deterministic=facts,
            judgments=attributed,
            rule_clause_ids=list(composition.rule_clause_ids),
            reasoning_summary=summary,
            draft_id=draft.draft_id,
            created_at=datetime.now(UTC),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    # ------------------------------------------------------------------ helpers

    def _verify(self, judgments: Judgments, documents) -> tuple[dict[str, VerifiedJudgment], list[str]]:
        checker = EvidenceChecker(documents)
        verified: dict[str, VerifiedJudgment] = {}
        if isinstance(judgments.coverage.judgment, CoverageJudgment):
            verified["coverage"] = verify_coverage(
                judgments.coverage.judgment, judgments.retrieval_log.returned_ids, checker
            )
        if isinstance(judgments.consistency.judgment, ConsistencyJudgment):
            verified["consistency"] = verify_consistency(judgments.consistency.judgment, checker)
        if isinstance(judgments.exposure.judgment, ExposureJudgment):
            verified["exposure"] = verify_exposure(judgments.exposure.judgment, checker)
        return verified, judgments.failures()

    def _attribute(self, v: VerifiedJudgment) -> AttributedJudgment:
        j = v.judgment
        verdict = (
            j.verdict if hasattr(j, "verdict") else ("NEEDS_SPECIALIST" if j.needs_specialist else "NO_SPECIALIST")
        )
        return AttributedJudgment(
            dimension=v.dimension,
            model_id=self._settings.model_id,
            prompt_version=self._settings.prompt_version,
            verdict=verdict,
            reasoning=j.reasoning,
            clause_citations=v.clause_ids,
            evidence=v.evidence,
            citations_verified=v.ok,
        )


def _citations(verified: dict[str, VerifiedJudgment], composition: Composition) -> list[DecisionCitation]:
    citations = [DecisionCitation(kind="clause", ref_id=c) for c in composition.rule_clause_ids]
    for v in verified.values():
        if not v.ok:
            continue
        citations += [DecisionCitation(kind="clause", ref_id=c) for c in v.clause_ids]
        citations += [DecisionCitation(kind="document", ref_id=e.doc_id, excerpt=e.excerpt[:500]) for e in v.evidence]
    return citations


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def build_summary(c: Composition, facts: DeterministicFacts, verified: dict[str, VerifiedJudgment]) -> str:
    """Plain-language summary assembled in code from the parts (ADR-009). No model restates numbers."""
    lines = [
        f"First decision: {c.outcome} ({c.source.replace('_', ' ')}). Basis: {c.rule}.",
        (
            f"Computed facts: policy in force {_yes_no(facts.policy_in_force)}; "
            f"deductible ${facts.deductible_applied:,.2f}; "
            f"net payable if covered ${facts.net_payable_if_covered:,.2f}; "
            f"total loss {_yes_no(facts.total_loss)}; above authority {_yes_no(facts.exceeds_authority)}; "
            f"injury reported {_yes_no(facts.injury_flag)}."
        ),
    ]
    for name in ("coverage", "consistency", "exposure"):
        v = verified.get(name)
        if v is not None:
            tag = "" if v.ok else " [citations failed verification]"
            lines.append(f"{name.capitalize()}{tag}: {v.judgment.reasoning}")
    if c.fallback_reason:
        lines.append(f"Fallback reason: {c.fallback_reason}")
    lines.append("Draft only: a licensed adjuster must confirm or override this decision.")
    return "\n".join(lines)[:4000]
