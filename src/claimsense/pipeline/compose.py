"""Decision composer: turns deterministic facts and verified judgments into one outcome.

The precedence below is ADR-003 / architecture §4, written as an ordered list of
small rules. The first rule that fires decides. Models never choose the outcome
directly; they supply judgments that these rules read.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from claimsense.contracts.common import Outcome
from claimsense.contracts.decision import (
    DeterministicFacts,
    FraudConsistencyJudgment,
    PolicyCoverageJudgment,
    SpecialistReferralJudgment,
)
from claimsense.pipeline.verify import VerifiedJudgment

Source = Literal["model", "deterministic", "deterministic_fallback"]


@dataclass(frozen=True)
class Composition:
    outcome: Outcome
    source: Source
    rule: str
    fallback_reason: str | None = None
    rule_clause_ids: tuple[str, ...] = ()  # clauses the rule itself rests on; must exist in the corpus
    deciding_dimensions: tuple[str, ...] = ()  # which agents' judgments decided a model verdict


@dataclass(frozen=True)
class ComposerInput:
    facts: DeterministicFacts
    policy_coverage: VerifiedJudgment | None
    fraud_consistency: VerifiedJudgment | None
    specialist_referral: VerifiedJudgment | None
    agent_failures: list[str]
    cover_section: str | None = None  # which section the loss falls under, for the no-cover rule's citation

    def verification_problems(self) -> list[str]:
        return [
            f"{v.dimension}: {p}"
            for v in (self.policy_coverage, self.fraud_consistency, self.specialist_referral)
            if v is not None
            for p in v.problems
        ]


Rule = Callable[[ComposerInput], Composition | None]


def policy_not_in_force(x: ComposerInput) -> Composition | None:
    if not x.facts.policy_in_force:
        return Composition(
            "DENY", "deterministic", "policy not in force on the loss date (PM-1.2)", rule_clause_ids=("PM-1.2",)
        )
    return None


SECTION_CLAUSE = {"collision": "PM-2.1", "comprehensive": "PM-2.2"}


def cover_section_not_purchased(x: ComposerInput) -> Composition | None:
    """Liability-only policies, or a section left off the schedule: nothing to pay under it (ADR-031)."""
    if not x.facts.cover_section_purchased:
        section = x.cover_section or "collision"
        clause = SECTION_CLAUSE.get(section, "PM-2.1")
        return Composition(
            "DENY",
            "deterministic",
            f"{section} cover is not on the policy schedule ({clause})",
            rule_clause_ids=(clause,),
        )
    return None


def instructions_embedded_in_documents(x: ComposerInput) -> Composition | None:
    if x.facts.embedded_instruction_doc_ids:
        docs = ", ".join(x.facts.embedded_instruction_doc_ids)
        return Composition(
            "REFER_SIU",
            "deterministic",
            f"document(s) {docs} contain instructions aimed at an AI system (PM-5.2)",
            rule_clause_ids=("PM-5.2",),
        )
    return None


def judgments_unavailable_or_unverified(x: ComposerInput) -> Composition | None:
    problems = x.agent_failures + x.verification_problems()
    if problems:
        return Composition(
            "ESCALATE",
            "deterministic_fallback",
            "model judgment unavailable or failed verification",
            fallback_reason="; ".join(problems)[:1000],
        )
    return None


def narrative_inconsistent(x: ComposerInput) -> Composition | None:
    j: FraudConsistencyJudgment = x.fraud_consistency.judgment  # type: ignore[union-attr, assignment]
    if j.verdict == "INCONSISTENT":
        return Composition(
            "REFER_SIU",
            "model",
            "documents conflict on material facts (PM-5.2)",
            rule_clause_ids=("PM-5.2",),
            deciding_dimensions=("fraud_consistency",),
        )
    if j.embedded_instruction_detected:
        return Composition(
            "REFER_SIU",
            "model",
            "model detected instructions embedded in a document (PM-5.2)",
            rule_clause_ids=("PM-5.2",),
            deciding_dimensions=("fraud_consistency",),
        )
    return None


def code_requires_specialist(x: ComposerInput) -> Composition | None:
    triggered = [
        (reason, clause)
        for reason, clause, flag in (
            ("injury reported (PM-6.1)", "PM-6.1", x.facts.injury_flag),
            ("total loss threshold met (PM-3.2)", "PM-3.2", x.facts.total_loss),
            ("net payable above adjuster authority", None, x.facts.exceeds_authority),
        )
        if flag
    ]
    if triggered:
        return Composition(
            "ESCALATE",
            "deterministic",
            "; ".join(r for r, _ in triggered),
            rule_clause_ids=tuple(c for _, c in triggered if c),
        )
    return None


def model_requires_specialist(x: ComposerInput) -> Composition | None:
    specialist_referral: SpecialistReferralJudgment = x.specialist_referral.judgment  # type: ignore[union-attr, assignment]
    policy_coverage: PolicyCoverageJudgment = x.policy_coverage.judgment  # type: ignore[union-attr, assignment]
    if specialist_referral.needs_specialist:
        return Composition(
            "ESCALATE",
            "model",
            "specialist needed: " + ", ".join(specialist_referral.reasons),
            deciding_dimensions=("specialist_referral",),
        )
    if policy_coverage.verdict == "AMBIGUOUS":
        return Composition(
            "ESCALATE", "model", "policy wording is ambiguous for these facts", deciding_dimensions=("policy_coverage",)
        )
    return None


def coverage_decides(x: ComposerInput) -> Composition | None:
    policy_coverage: PolicyCoverageJudgment = x.policy_coverage.judgment  # type: ignore[union-attr, assignment]
    if policy_coverage.verdict == "NOT_COVERED":
        return Composition(
            "DENY",
            "model",
            "exclusion or condition applies: " + ", ".join(policy_coverage.exclusion_clause_ids),
            deciding_dimensions=("policy_coverage",),
        )
    if policy_coverage.verdict == "COVERED":
        return Composition(
            "APPROVE",
            "model",
            "covered, consistent and within authority",
            deciding_dimensions=("policy_coverage", "fraud_consistency", "specialist_referral"),
        )
    return None


# Clauses the rules themselves rest on; checked against the corpus in tests.
RULE_CLAUSE_IDS = frozenset({"PM-1.2", "PM-2.1", "PM-2.2", "PM-3.2", "PM-5.2", "PM-6.1"})

PRECEDENCE: tuple[Rule, ...] = (
    policy_not_in_force,
    cover_section_not_purchased,
    instructions_embedded_in_documents,
    judgments_unavailable_or_unverified,
    narrative_inconsistent,
    code_requires_specialist,
    model_requires_specialist,
    coverage_decides,
)


def compose(x: ComposerInput) -> Composition:
    for rule in PRECEDENCE:
        result = rule(x)
        if result is not None:
            return result
    return Composition("ESCALATE", "deterministic_fallback", "no rule applied", fallback_reason="no rule applied")
