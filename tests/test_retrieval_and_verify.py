"""Clause retrieval and citation verification."""

from claimsense.contracts.decision import EvidenceCitation, Inconsistency
from claimsense.contracts.dms import Document
from claimsense.pipeline.verify import (
    EvidenceChecker,
    verify_fraud_consistency,
    verify_policy_coverage,
    verify_specialist_referral,
)
from claimsense.retrieval import RetrievalLog
from tests.conftest import fraud_consistency, policy_coverage, specialist_referral


def test_search_finds_relevant_clauses(retriever):
    assert retriever.search("driver who is not a named driver")[0].clause_id == "PM-4.1"
    assert retriever.search("ride-hailing hire or reward")[0].clause_id == "PM-4.2"
    assert retriever.search("windscreen glass breakage")[0].clause_id == "PM-2.2"


def test_search_by_clause_id(retriever):
    assert retriever.search("END-PD")[0].clause_id == "END-PD"


def test_search_returns_nothing_for_unrelated_query(retriever):
    assert retriever.search("zzz qqq") == []


def test_retrieval_log_records_returned_ids(retriever):
    log = RetrievalLog()
    log.add("collision", retriever.search("collision damage", top_k=3))
    assert log.queries == ["collision"]
    assert "PM-2.1" in log.returned_ids and len(log.returned_ids) <= 3


DOCS = [
    Document(doc_id="DOC-0001-A", claim_id="CLM-0001", type="FNOL", text="Stopped at red light on Main St."),
    Document(
        doc_id="DOC-0001-B",
        claim_id="CLM-0001",
        type="PHOTOS",
        text="Rear damage.",
        metadata={"taken": "2026-09-18T12:02"},
    ),
]
CHECK = EvidenceChecker(DOCS)


def test_coverage_with_retrieved_clause_and_exact_excerpt_is_verified():
    j = policy_coverage(evidence=[EvidenceCitation(doc_id="DOC-0001-A", excerpt="stopped at  red light")])
    assert verify_policy_coverage(j, {"PM-2.1"}, CHECK).ok


def test_clause_not_retrieved_in_this_run_is_rejected():
    v = verify_policy_coverage(policy_coverage(applicable=["PM-2.1", "PM-9.9"]), {"PM-2.1"}, CHECK)
    assert not v.ok and "PM-9.9 was not retrieved" in v.problems[0]


def test_paraphrased_excerpt_is_rejected():
    j = policy_coverage(evidence=[EvidenceCitation(doc_id="DOC-0001-A", excerpt="waiting at a red signal")])
    assert not verify_policy_coverage(j, {"PM-2.1"}, CHECK).ok


def test_document_from_another_claim_is_rejected():
    j = specialist_referral(evidence=[EvidenceCitation(doc_id="DOC-2044-NOTE", excerpt="anything")])
    v = verify_specialist_referral(j, CHECK)
    assert not v.ok and "not on this claim" in v.problems[0]


def test_excerpt_may_quote_photo_metadata():
    j = specialist_referral(evidence=[EvidenceCitation(doc_id="DOC-0001-B", excerpt="2026-09-18T12:02")])
    assert verify_specialist_referral(j, CHECK).ok


def test_not_covered_requires_an_exclusion_clause():
    assert not verify_policy_coverage(policy_coverage("NOT_COVERED", applicable=[]), set(), CHECK).ok


def test_inconsistent_requires_two_pieces_of_evidence():
    one = [EvidenceCitation(doc_id="DOC-0001-A", excerpt="Main St")]
    two = one + [EvidenceCitation(doc_id="DOC-0001-B", excerpt="Rear damage")]
    assert not verify_fraud_consistency(
        fraud_consistency("INCONSISTENT", [Inconsistency(description="x", conflicting_evidence=one)]), CHECK
    ).ok
    assert verify_fraud_consistency(
        fraud_consistency("INCONSISTENT", [Inconsistency(description="x", conflicting_evidence=two)]), CHECK
    ).ok
