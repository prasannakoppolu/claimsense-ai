"""Claims Management System (CMS) contracts.

Reads:  GET /cms/claims/{claim_id}            -> Claim
        GET /cms/claims?assigned_to={user_id}  -> ClaimList
Writes: PUT  /cms/claims/{claim_id}/draft-decision      (co-pilot)   DraftDecisionWrite -> DraftDecisionRecord
        POST /cms/claims/{claim_id}/adjuster-decision   (adjuster)   AdjusterDecisionWrite -> AdjusterDecisionRecord
See docs/milestone-2/05-system-contracts.md for idempotency rules.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, NaiveDatetime, StringConstraints, model_validator

from .common import (
    ClaimId,
    ClauseId,
    Contract,
    CoverSection,
    DocId,
    Money,
    Outcome,
    PolicyId,
    Region,
    UserId,
)

LossType = Literal["COLLISION", "GLASS", "THEFT", "WEATHER", "MECHANICAL", "VANDALISM", "FIRE", "ANIMAL"]
ClaimStatus = Literal["OPEN", "DRAFT_PENDING_ADJUSTER", "CONFIRMED", "CLOSED"]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Claim(Contract):
    claim_id: ClaimId
    policy_id: PolicyId
    loss_datetime: NaiveDatetime
    reported_datetime: NaiveDatetime
    loss_type: LossType
    cover_section: CoverSection
    location: Annotated[str, StringConstraints(max_length=120)] | None = None  # None: not recorded
    assigned_adjuster: UserId  # source of entitlement for access control (ADR-002)
    region: Region
    legacy_fraud_score: Annotated[int, Field(ge=0, le=100)]  # context only, never a routing rule (ADR-006)
    prior_claims_36m: Annotated[int, Field(ge=0)] | None = None  # None: not recorded
    prior_claims_12m: Annotated[int, Field(ge=0)] | None = None
    injury_reported: bool
    repair_estimate_total: Money  # 0 when no estimate has been received yet
    status: ClaimStatus = "OPEN"
    # Fields the client's CMS export carries (ADR-031). Claimant-supplied text is untrusted, like documents.
    incident_type: Annotated[str, StringConstraints(max_length=60)] | None = None  # the client's own label
    incident_description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    damage_description: Annotated[str, StringConstraints(max_length=1000)] | None = None
    police_report_filed: bool | None = None
    vehicle_vin: Annotated[str, StringConstraints(max_length=17)] | None = None
    # The status the client's own process gave this claim. Context and evaluation only: never an input
    # to the decision, and never shown to the agents.
    historical_status: Annotated[str, StringConstraints(max_length=40)] | None = None
    synthetic: Literal[True] = True

    @model_validator(mode="after")
    def reported_not_before_loss(self):
        if self.reported_datetime < self.loss_datetime:
            raise ValueError("reported_datetime precedes loss_datetime")
        return self


class ClaimSummary(Contract):
    claim_id: ClaimId
    status: ClaimStatus
    loss_type: LossType
    assigned_adjuster: UserId


class ClaimList(Contract):
    items: list[ClaimSummary]


class ClaimRecordList(Contract):
    """Full claim records the acting user is entitled to (data access boundary, GET /cms/claims)."""

    items: list[Claim]


class DecisionCitation(Contract):
    kind: Literal["clause", "document"]
    ref_id: ClauseId | DocId
    excerpt: Annotated[str, StringConstraints(max_length=500)] = ""


class DraftDecisionWrite(Contract):
    """Body of PUT /cms/claims/{claim_id}/draft-decision.

    Header ``Idempotency-Key`` MUST equal ``str(run_id)``.
    """

    claim_id: ClaimId
    run_id: UUID
    outcome: Outcome
    outcome_source: Literal["model", "deterministic", "deterministic_fallback"]
    reasoning_summary: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    citations: list[DecisionCitation]
    net_payable_if_covered: Money
    model_id: str | None  # None when outcome_source is deterministic
    prompt_version: str
    created_at: datetime
    synthetic: Literal[True] = True


class DraftDecisionRecord(Contract):
    draft_id: UUID
    claim_id: ClaimId
    run_id: UUID
    version: Annotated[int, Field(ge=1)]
    status: Literal["DRAFT_PENDING_ADJUSTER", "SUPERSEDED"]
    body_sha256: Sha256
    replayed: bool  # True when the response is a replay of an earlier identical write


class AdjusterDecisionWrite(Contract):
    """Body of POST /cms/claims/{claim_id}/adjuster-decision. Written only by a licensed adjuster.

    Header ``Idempotency-Key`` MUST equal ``str(confirmation_id)``.
    """

    confirmation_id: UUID
    claim_id: ClaimId
    draft_id: UUID
    adjuster_id: UserId
    action: Literal["CONFIRM", "OVERRIDE"]
    final_outcome: Outcome
    override_reason: Annotated[str, StringConstraints(max_length=2000)] | None = None
    decided_at: datetime

    @model_validator(mode="after")
    def override_needs_reason(self):
        if self.action == "OVERRIDE" and not self.override_reason:
            raise ValueError("override_reason is required when action is OVERRIDE")
        return self


class AdjusterDecisionRecord(Contract):
    confirmation_id: UUID
    claim_id: ClaimId
    status: Literal["CONFIRMED"]
    final_outcome: Outcome
    replayed: bool
