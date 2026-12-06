"""Citation verification: model citations are checked in code before they are trusted (ADR-005).

A clause citation is valid only if that clause ID was returned by `search_clauses`
in this run. An evidence citation is valid only if the document belongs to this
claim and the excerpt appears in that document's text or metadata.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel

from claimsense.contracts.decision import (
    EvidenceCitation,
    FraudConsistencyJudgment,
    PolicyCoverageJudgment,
    SpecialistReferralJudgment,
)
from claimsense.contracts.dms import Document

MIN_CONFLICTING_EVIDENCE = 2  # SC-4: a referral needs at least two conflicting pieces of evidence

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def _normalise(text: str) -> str:
    text = text.translate(_QUOTES).lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip().strip("\"'").removesuffix("...").removesuffix("…").strip()


@dataclass(frozen=True)
class VerifiedJudgment:
    dimension: str
    judgment: BaseModel
    clause_ids: list[str]
    evidence: list[EvidenceCitation]
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


class EvidenceChecker:
    """Checks excerpts against the claim's own documents."""

    def __init__(self, documents: list[Document]) -> None:
        self._searchable = {
            d.doc_id: _normalise(d.text + " " + (json.dumps(d.metadata) if d.metadata else "")) for d in documents
        }

    def problems(self, evidence: list[EvidenceCitation]) -> list[str]:
        found = []
        for item in evidence:
            haystack = self._searchable.get(item.doc_id)
            if haystack is None:
                found.append(f"cites document {item.doc_id} which is not on this claim")
            elif not _normalise(item.excerpt) or _normalise(item.excerpt) not in haystack:
                found.append(f"excerpt not found in {item.doc_id}: {item.excerpt[:60]!r}")
        return found


def verify_policy_coverage(
    j: PolicyCoverageJudgment, retrieved_ids: set[str], checker: EvidenceChecker
) -> VerifiedJudgment:
    cited = list(dict.fromkeys(j.applicable_clause_ids + j.exclusion_clause_ids))
    problems = [f"clause {c} was not retrieved in this run" for c in cited if c not in retrieved_ids]
    if j.verdict == "COVERED" and not j.applicable_clause_ids:
        problems.append("COVERED without an applicable clause")
    if j.verdict == "NOT_COVERED" and not j.exclusion_clause_ids:
        problems.append("NOT_COVERED without an exclusion or condition clause")
    problems += checker.problems(j.evidence)
    return VerifiedJudgment("policy_coverage", j, cited, list(j.evidence), problems)


def verify_fraud_consistency(j: FraudConsistencyJudgment, checker: EvidenceChecker) -> VerifiedJudgment:
    evidence = [e for inc in j.inconsistencies for e in inc.conflicting_evidence]
    problems = checker.problems(evidence)
    if j.verdict == "INCONSISTENT" and not any(
        len(inc.conflicting_evidence) >= MIN_CONFLICTING_EVIDENCE for inc in j.inconsistencies
    ):
        problems.append(f"INCONSISTENT without an inconsistency citing {MIN_CONFLICTING_EVIDENCE}+ pieces of evidence")
    return VerifiedJudgment("fraud_consistency", j, [], evidence, problems)


def verify_specialist_referral(j: SpecialistReferralJudgment, checker: EvidenceChecker) -> VerifiedJudgment:
    problems = checker.problems(j.evidence)
    if j.needs_specialist and not j.reasons:
        problems.append("needs_specialist without a reason")
    return VerifiedJudgment("specialist_referral", j, [], list(j.evidence), problems)
