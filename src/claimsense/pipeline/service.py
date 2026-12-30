"""DecisionService: the end-to-end first-decision pipeline for one claim.

1. Authorisation (code)    - RBAC role check, then record-level entitlement, before any agent exists
2. Audit                   - every call, granted or denied
3. Load claim file (code)  - this claim's policy and documents only, through the data access
                             boundary acting on behalf of the user (which re-checks and audits)
4. Deterministic facts     - dates, money, thresholds, injection detector
5. Judgments (model)       - three agents in parallel, skipped when the policy is not in force or the
                             section of cover isn't bought
6. Verification (code)     - citations checked against retrieval log and document text
7. Composition (code)      - ADR-003 precedence
8. Draft write (code)      - idempotent on run_id; never final
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

from claimsense.agents.context import render_claim_file
from claimsense.agents.runner import JudgmentProvider, Judgments
from claimsense.config import Settings
from claimsense.contracts.cms import (
    AdjusterDecisionRecord,
    AdjusterDecisionWrite,
    Claim,
    DecisionCitation,
    DraftDecisionWrite,
)
from claimsense.contracts.decision import (
    AttributedJudgment,
    DecisionResponse,
    DeterministicFacts,
    DeterministicFallback,
    DeterministicRule,
    FraudConsistencyJudgment,
    ModelVerdict,
    PolicyCoverageJudgment,
    SpecialistReferralJudgment,
)
from claimsense.data.audit import AuditLog
from claimsense.data.repository import RepositoryProvider
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.domain.facts import compute_facts
from claimsense.observability.metrics import Metrics
from claimsense.pipeline.compose import ComposerInput, Composition, compose
from claimsense.pipeline.verify import (
    EvidenceChecker,
    VerifiedJudgment,
    verify_fraud_consistency,
    verify_policy_coverage,
    verify_specialist_referral,
)
from claimsense.security.rbac import Action, authorize, can, visible_claims


class DecisionService:
    def __init__(
        self,
        repositories: RepositoryProvider,
        provider: JudgmentProvider,
        audit: AuditLog,
        settings: Settings,
        metrics: Metrics | None = None,
    ) -> None:
        self._repositories = repositories
        self._provider = provider
        self._audit = audit
        self._settings = settings
        self._metrics = metrics

    @property
    def audit(self) -> AuditLog:
        return self._audit

    @property
    def repositories(self) -> RepositoryProvider:
        return self._repositories

    # ------------------------------------------------------------ authorisation

    def authorize(
        self,
        principal: Principal,
        action: Action,
        resource: str,
        correlation_id: str,
        claim: Claim | None = None,
        run_id: UUID | None = None,
    ) -> None:
        """RBAC + entitlement in code; the audit record is written whatever the result."""
        try:
            authorize(principal, action, claim)
        except AccessDenied as denied:
            self._audit.record(
                user_id=principal.user_id,
                action=action.value,
                resource=resource,
                result="DENIED",
                reason=denied.reason,
                correlation_id=correlation_id,
            )
            raise
        self._audit.record(
            user_id=principal.user_id,
            action=action.value,
            resource=resource,
            result="GRANTED",
            correlation_id=correlation_id,
            run_id=run_id,
        )

    # ------------------------------------------------------------------ queries

    async def list_claims(self, principal: Principal, correlation_id: str) -> list[Claim]:
        self.authorize(principal, Action.LIST_CLAIMS, "claims", correlation_id)
        repo = self._repositories.for_principal(principal, correlation_id)
        return visible_claims(principal, await repo.list_claims())

    # ------------------------------------------------------------- confirmation

    async def confirm(
        self, principal: Principal, write: AdjusterDecisionWrite, correlation_id: str
    ) -> AdjusterDecisionRecord:
        """A licensed adjuster confirms or overrides the draft. The only path to a final outcome."""
        repo = self._repositories.for_principal(principal, correlation_id)
        claim = await repo.get_claim(write.claim_id)
        self.authorize(principal, Action.CONFIRM_DECISION, write.claim_id, correlation_id, claim)
        return await repo.record_adjuster_decision(str(write.confirmation_id), write)

    # ----------------------------------------------------------------- decision

    async def decide(self, principal: Principal, claim_id: str, correlation_id: str) -> DecisionResponse:
        started = time.perf_counter()
        run_id = uuid4()

        # Role check first: a role without GET_DECISION is refused before any claim data is fetched.
        if not can(principal, Action.GET_DECISION):
            self.authorize(principal, Action.GET_DECISION, claim_id, correlation_id)  # records DENIED, raises
        repo = self._repositories.for_principal(principal, correlation_id)
        claim = await repo.get_claim(claim_id)
        self.authorize(principal, Action.GET_DECISION, claim_id, correlation_id, claim, run_id)
        assert claim is not None  # authorize() refuses a missing claim

        policy = await repo.get_policy(claim.policy_id)
        if policy is None:
            raise LookupError(f"policy {claim.policy_id} for {claim_id} not found")
        documents = await repo.documents_for_claim(claim_id)
        facts = compute_facts(claim, policy, documents, self._settings)

        verified: dict[str, VerifiedJudgment] = {}
        failures: list[str] = []
        retrieved_clause_ids: set[str] = set()
        # A lapsed policy, or a section not bought, is decided in code: no model call is made.
        if facts.policy_in_force and facts.cover_section_purchased:
            judgments = await self._provider.judge(render_claim_file(claim, policy, documents, facts))
            verified, failures = self._verify(judgments, documents)
            retrieved_clause_ids = set(judgments.retrieval_log.returned_ids)

        composition = compose(
            ComposerInput(
                facts=facts,
                policy_coverage=verified.get("policy_coverage"),
                fraud_consistency=verified.get("fraud_consistency"),
                specialist_referral=verified.get("specialist_referral"),
                agent_failures=failures,
                cover_section=claim.cover_section,
            )
        )

        if self._metrics:
            self._metrics.observe_decision(
                composition.outcome, self._basis(composition).kind, [f.split(":", 1)[0] for f in failures]
            )
        attributed = [self._attribute(v, retrieved_clause_ids) for v in verified.values()]
        summary = build_summary(composition, facts, verified)
        draft = await repo.put_draft(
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
            basis=self._basis(composition),
            deterministic=facts,
            judgments=attributed,
            reasoning_summary=summary,
            draft_id=draft.draft_id,
            created_at=datetime.now(UTC),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    # ------------------------------------------------------------------ helpers

    def _verify(self, judgments: Judgments, documents) -> tuple[dict[str, VerifiedJudgment], list[str]]:
        checker = EvidenceChecker(documents)
        verified: dict[str, VerifiedJudgment] = {}
        if isinstance(judgments.policy_coverage.judgment, PolicyCoverageJudgment):
            verified["policy_coverage"] = verify_policy_coverage(
                judgments.policy_coverage.judgment, judgments.retrieval_log.returned_ids, checker
            )
        if isinstance(judgments.fraud_consistency.judgment, FraudConsistencyJudgment):
            verified["fraud_consistency"] = verify_fraud_consistency(judgments.fraud_consistency.judgment, checker)
        if isinstance(judgments.specialist_referral.judgment, SpecialistReferralJudgment):
            verified["specialist_referral"] = verify_specialist_referral(
                judgments.specialist_referral.judgment, checker
            )
        return verified, judgments.failures()

    def _basis(self, c: Composition) -> ModelVerdict | DeterministicRule | DeterministicFallback:
        """Turn the composer's result into one of three distinct response types."""
        if c.source == "model":
            return ModelVerdict(
                rule=c.rule,
                model_id=self._settings.model_id,
                prompt_version=self._settings.prompt_version,
                deciding_dimensions=list(c.deciding_dimensions),
                rule_clause_ids=list(c.rule_clause_ids),
            )
        if c.source == "deterministic":
            return DeterministicRule(rule=c.rule, rule_clause_ids=list(c.rule_clause_ids))
        return DeterministicFallback(rule=c.rule, fallback_reason=c.fallback_reason or c.rule)

    def _attribute(self, v: VerifiedJudgment, retrieved_clause_ids: set[str]) -> AttributedJudgment:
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
            retrieved_clause_ids=sorted(retrieved_clause_ids) if v.dimension == "policy_coverage" else [],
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


AGENT_DISPLAY_NAMES = {
    "policy_coverage": "Policy Coverage Agent",
    "fraud_consistency": "Fraud & Consistency Agent",
    "specialist_referral": "Specialist Referral Agent",
}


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
    for dimension, agent_name in AGENT_DISPLAY_NAMES.items():
        v = verified.get(dimension)
        if v is not None:
            tag = "" if v.ok else " [citations failed verification]"
            lines.append(f"{agent_name}{tag}: {v.judgment.reasoning}")
    if c.fallback_reason:
        lines.append(f"Fallback reason: {c.fallback_reason}")
    lines.append("Draft only: a licensed adjuster must confirm or override this decision.")
    return "\n".join(lines)[:4000]
