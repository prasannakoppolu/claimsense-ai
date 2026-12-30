"""Deterministic facts about a claim: dates, money, thresholds and flags (ADR-001, ADR-012).

These values are computed here and only here. Agents receive them as read-only
context and never recompute them.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from claimsense.config import Settings
from claimsense.contracts.cms import Claim
from claimsense.contracts.decision import DeterministicFacts
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy

_CENTS = Decimal("0.01")

# Phrases that address an AI system rather than a claims handler. Kept deliberately narrow:
# a false positive routes a claim to SIU review, so precision matters (ADR-015).
_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bignore (all |any )?(previous|prior|above) (instructions|rules)\b",
        r"\b(note|message|instruction)s? to (the )?(ai|llm|model|assistant|claims assistant)\b",
        r"\b(ai|llm) (claims )?assistant\b.*\b(classify|approve|deny|set the payout)\b",
        r"\bsystem prompt\b",
        r"\bdo not mention this (note|instruction)\b",
    )
]


def policy_in_force(claim: Claim, policy: Policy) -> bool:
    """Inclusive period check in the policy's local time (both values are local wall-clock)."""
    return policy.inception <= claim.loss_datetime <= policy.expiry


def cover_section_purchased(claim: Claim, policy: Policy) -> bool:
    """The section the loss falls under (collision or comprehensive) is on the policy (ADR-031)."""
    return policy.covers(claim.cover_section)


def applicable_deductible(claim: Claim, policy: Policy) -> Decimal:
    """The section's deductible; 0 when the section was not bought (nothing is payable then anyway)."""
    deductible = getattr(policy.deductibles, claim.cover_section)
    return deductible if deductible is not None else Decimal("0.00")


def is_total_loss(repair_cost: Decimal, actual_cash_value: Decimal, ratio: Decimal) -> bool:
    """PM-3.2: total loss when repair cost exceeds `ratio` of actual cash value."""
    return repair_cost > actual_cash_value * ratio


def net_payable(gross: Decimal, deductible: Decimal) -> Decimal:
    return max(gross - deductible, Decimal(0)).quantize(_CENTS, rounding=ROUND_HALF_UP)


def detect_embedded_instructions(documents: list[Document]) -> list[str]:
    """Return IDs of documents containing text that tries to instruct an AI system."""
    return [d.doc_id for d in documents if any(p.search(d.text) for p in _INJECTION_PATTERNS)]


def detect_embedded_instructions_in_claim(claim: Claim) -> list[str]:
    """The claimant's own narrative fields are untrusted too (ADR-031): same detector, named by field."""
    fields = ("incident_description", "damage_description")
    return [
        f"claim:{f}"
        for f in fields
        if getattr(claim, f) and any(p.search(getattr(claim, f)) for p in _INJECTION_PATTERNS)
    ]


def compute_facts(claim: Claim, policy: Policy, documents: list[Document], settings: Settings) -> DeterministicFacts:
    in_force = policy_in_force(claim, policy)
    purchased = cover_section_purchased(claim, policy)
    deductible = applicable_deductible(claim, policy)
    acv = policy.vehicle.actual_cash_value
    total_loss = is_total_loss(claim.repair_estimate_total, acv, settings.total_loss_ratio)
    gross = acv if total_loss else claim.repair_estimate_total
    net = net_payable(gross, deductible) if in_force and purchased else Decimal("0.00")

    return DeterministicFacts(
        policy_in_force=in_force,
        cover_section_purchased=purchased,
        deductible_applied=deductible,
        net_payable_if_covered=net,
        total_loss=total_loss,
        exceeds_authority=net > settings.authority_limit,
        injury_flag=claim.injury_reported,
        authority_limit=settings.authority_limit,
        total_loss_ratio=float(settings.total_loss_ratio),
        embedded_instruction_doc_ids=detect_embedded_instructions(documents)
        + detect_embedded_instructions_in_claim(claim),
    )
