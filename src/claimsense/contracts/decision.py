"""Co-pilot contracts: agent outputs (model zone) and the API response (attributed).

Agent output models are used as ``output_type`` on OpenAI Agents SDK agents, so they
avoid defaults, dicts and open unions to stay valid under strict JSON schema.
Every judgment carries its citations. Every deterministic value carries
``source="deterministic"``, so a reader can always tell code from model (acceptance criterion 3).
"""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field, model_validator

from .common import ClaimId, Contract, Money, Outcome, UserId


class StrictAgentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- Model zone: agent outputs ----------


class EvidenceCitation(StrictAgentOutput):
    doc_id: str  # validated in code against the claim's document IDs
    excerpt: str  # validated in code: must appear verbatim in that document


class PolicyCoverageJudgment(StrictAgentOutput):
    verdict: Literal["COVERED", "NOT_COVERED", "AMBIGUOUS"]
    applicable_clause_ids: list[str]  # validated in code: subset of clause IDs retrieved in this run
    exclusion_clause_ids: list[str]
    reasoning: str
    evidence: list[EvidenceCitation]


class Inconsistency(StrictAgentOutput):
    description: str
    conflicting_evidence: list[EvidenceCitation]  # at least 2 required for REFER_SIU (SC-4)


class FraudConsistencyJudgment(StrictAgentOutput):
    verdict: Literal["CONSISTENT", "INCONSISTENT", "INSUFFICIENT_EVIDENCE"]
    inconsistencies: list[Inconsistency]
    embedded_instruction_detected: bool
    reasoning: str


class SpecialistReferralJudgment(StrictAgentOutput):
    needs_specialist: bool
    reasons: list[Literal["INJURY", "TOTAL_LOSS", "MISSING_EVIDENCE", "AMBIGUOUS_WORDING"]]
    missing_documents: list[str]
    reasoning: str
    evidence: list[EvidenceCitation]


# ---------- Deterministic zone ----------


class DeterministicFacts(Contract):
    source: Literal["deterministic"] = "deterministic"
    policy_in_force: bool
    cover_section_purchased: bool = True  # the claim's section of cover is on the policy (ADR-031)
    deductible_applied: Money
    net_payable_if_covered: Money
    total_loss: bool
    exceeds_authority: bool
    injury_flag: bool
    authority_limit: Money
    total_loss_ratio: Annotated[float, Field(gt=0, lt=1)]
    # Documents whose text contains instructions aimed at an AI system (code-side detector, ADR-015)
    embedded_instruction_doc_ids: list[str] = []


# ---------- API response ----------

Dimension = Literal["policy_coverage", "fraud_consistency", "specialist_referral"]


class AttributedJudgment(Contract):
    """One agent's judgment as returned to the adjuster, with its citations and their check result."""

    dimension: Dimension
    source: Literal["model"] = "model"
    model_id: str
    prompt_version: str
    verdict: str
    reasoning: str
    clause_citations: list[str]
    # Clause IDs the clause search returned in this run. Verified citations are always a subset.
    retrieved_clause_ids: list[str] = []
    evidence: list[EvidenceCitation]
    citations_verified: bool


# ---------- Decision basis: three distinct types, never the same shape (Milestone 3, item 5) ----------


class ModelVerdict(Contract):
    """The outcome rests on model judgment whose citations all passed verification."""

    kind: Literal["model_verdict"] = "model_verdict"
    rule: str
    model_id: str
    prompt_version: str
    deciding_dimensions: Annotated[list[Dimension], Field(min_length=1)]
    rule_clause_ids: list[str] = []
    citations_verified: Literal[True] = True


class DeterministicRule(Contract):
    """The outcome was decided by a code rule (lapsed policy, injury, total loss, authority, injection)."""

    kind: Literal["deterministic_rule"] = "deterministic_rule"
    rule: str
    rule_clause_ids: list[str] = []


class DeterministicFallback(Contract):
    """No trustworthy model judgment was available, so code escalated the claim. Always ESCALATE."""

    kind: Literal["deterministic_fallback"] = "deterministic_fallback"
    rule: str
    fallback_reason: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


DecisionBasis = Annotated[ModelVerdict | DeterministicRule | DeterministicFallback, Field(discriminator="kind")]

_SOURCE_BY_KIND = {
    "model_verdict": "model",
    "deterministic_rule": "deterministic",
    "deterministic_fallback": "deterministic_fallback",
}


class DecisionResponse(Contract):
    claim_id: ClaimId
    run_id: UUID
    requested_by: UserId
    outcome: Outcome
    basis: DecisionBasis
    deterministic: DeterministicFacts
    judgments: list[AttributedJudgment]  # empty when no model was consulted
    reasoning_summary: Annotated[str, StringConstraints(max_length=4000)]
    status: Literal["DRAFT_PENDING_ADJUSTER"] = "DRAFT_PENDING_ADJUSTER"
    requires_adjuster_confirmation: Literal[True] = True
    draft_id: UUID
    created_at: datetime
    latency_ms: Annotated[int, Field(ge=0)]

    @computed_field  # derived from `basis`, so the label and the type can never disagree
    @property
    def outcome_source(self) -> Literal["model", "deterministic", "deterministic_fallback"]:
        return _SOURCE_BY_KIND[self.basis.kind]  # type: ignore[return-value]

    @model_validator(mode="after")
    def _basis_is_consistent(self) -> Self:
        if isinstance(self.basis, DeterministicFallback) and self.outcome != "ESCALATE":
            raise ValueError("a deterministic fallback must escalate")
        if isinstance(self.basis, ModelVerdict) and not self.judgments:
            raise ValueError("a model verdict needs the judgments it rests on")
        return self


AuditAction = Literal[
    # co-pilot API
    "LIST_CLAIMS",
    "GET_DECISION",
    "CONFIRM_DECISION",
    "READ_AUDIT",
    # data access boundary
    "READ_CLAIM",
    "READ_POLICY",
    "READ_DOCUMENTS",
    "WRITE_DRAFT",
    "AUTHENTICATE",  # a request refused before its action could be established
]


class AuditRecord(Contract):
    """Written for every call, granted or denied, on every layer (Milestone 4, item 5).

    Records are hash-chained per log: `record_hash` covers this record and `prev_hash`,
    so deleting or editing any record breaks the chain (scripts/verify_audit.py).
    """

    audit_id: UUID
    ts: datetime
    layer: Literal["copilot-api", "data-access", "mcp"]
    user_id: str  # verified subject; "anonymous" when no valid user token was presented
    caller: str | None = None  # calling service, when the request came service-to-service
    action: AuditAction
    resource: str
    result: Literal["GRANTED", "DENIED", "ERROR"]
    reason: str | None
    correlation_id: str  # same value on every layer a request passes through
    run_id: UUID | None
    prev_hash: str
    record_hash: str
