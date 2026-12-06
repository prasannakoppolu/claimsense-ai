"""Co-pilot contracts: agent outputs (model zone) and the API response (attributed).

Agent output models are used as ``output_type`` on OpenAI Agents SDK agents, so they
avoid defaults, dicts and open unions to stay valid under strict JSON schema.
Every judgment carries its citations. Every deterministic value carries
``source="deterministic"``, so a reader can always tell code from model (acceptance criterion 3).
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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


class AttributedJudgment(Contract):
    dimension: Literal["policy_coverage", "fraud_consistency", "specialist_referral"]
    source: Literal["model"] = "model"
    model_id: str
    prompt_version: str
    verdict: str
    reasoning: str
    clause_citations: list[str]
    evidence: list[EvidenceCitation]
    citations_verified: bool


class DecisionResponse(Contract):
    claim_id: ClaimId
    run_id: UUID
    requested_by: UserId
    outcome: Outcome
    outcome_source: Literal["model", "deterministic", "deterministic_fallback"]
    fallback_reason: str | None
    deterministic: DeterministicFacts
    judgments: list[AttributedJudgment]  # empty when outcome_source is deterministic
    # Clauses the deciding precedence rule rests on (e.g. PM-1.2 for a lapsed policy). Deterministic.
    rule_clause_ids: list[str] = []
    reasoning_summary: Annotated[str, StringConstraints(max_length=4000)]
    status: Literal["DRAFT_PENDING_ADJUSTER"] = "DRAFT_PENDING_ADJUSTER"
    requires_adjuster_confirmation: Literal[True] = True
    draft_id: UUID
    created_at: datetime
    latency_ms: Annotated[int, Field(ge=0)]


class AuditRecord(Contract):
    """Written for every call, granted or denied (Milestone 4, item 5)."""

    audit_id: UUID
    ts: datetime
    user_id: str  # raw subject from the token, even when it is not a known user
    action: Literal["GET_DECISION", "LIST_CLAIMS", "CONFIRM_DECISION", "OVERRIDE_DECISION"]
    resource: str
    result: Literal["GRANTED", "DENIED", "ERROR"]
    reason: str | None
    correlation_id: str
    run_id: UUID | None
