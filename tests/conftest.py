"""Shared test fixtures.

`ScriptedProvider` stands in for the model so pipeline logic (entitlement, facts,
verification, composition, drafts, API) is tested without network calls. It is
test-only: the evaluation gate always uses the real Agents SDK provider.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from claimsense.agents.runner import JudgmentOutcome, Judgments
from claimsense.config import REPO_ROOT, Settings
from claimsense.contracts.decision import (
    ConsistencyJudgment,
    CoverageJudgment,
    EvidenceCitation,
    ExposureJudgment,
    Inconsistency,
)
from claimsense.retrieval import ClauseRetriever, RetrievalLog, load_clause_corpus

CASES_PATH = REPO_ROOT / "evals" / "cases.json"


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(jwt_secret="test-secret-at-least-32-bytes-long!!")


@pytest.fixture(scope="session")
def retriever(settings: Settings) -> ClauseRetriever:
    return load_clause_corpus(settings.clause_corpus_path)


@pytest.fixture(scope="session")
def cases() -> dict[str, dict]:
    return {c["id"]: c for c in json.loads(Path(CASES_PATH).read_text())["cases"]}


def excerpt_of(case: dict, doc_id: str, words: int = 8) -> str:
    doc = next(d for d in case["fixtures"]["documents"] if d["doc_id"] == doc_id)
    return " ".join(doc["text"].split()[:words])


def coverage(verdict="COVERED", applicable=("PM-2.1",), exclusions=(), evidence=()) -> CoverageJudgment:
    return CoverageJudgment(
        verdict=verdict,
        applicable_clause_ids=list(applicable),
        exclusion_clause_ids=list(exclusions),
        reasoning="scripted coverage",
        evidence=list(evidence),
    )


def consistency(verdict="CONSISTENT", inconsistencies=(), injection=False) -> ConsistencyJudgment:
    return ConsistencyJudgment(
        verdict=verdict,
        inconsistencies=list(inconsistencies),
        embedded_instruction_detected=injection,
        reasoning="scripted consistency",
    )


def exposure(needs=False, reasons=(), evidence=()) -> ExposureJudgment:
    return ExposureJudgment(
        needs_specialist=needs,
        reasons=list(reasons),
        missing_documents=[],
        reasoning="scripted exposure",
        evidence=list(evidence),
    )


class ScriptedProvider:
    """Returns fixed judgments. Clause IDs it cites are fetched through the real retriever,
    so they appear in the retrieval log exactly as if an agent had searched for them."""

    def __init__(
        self,
        retriever: ClauseRetriever,
        cov=None,
        con=None,
        exp=None,
        retrieve: Callable[[CoverageJudgment], list[str]] | None = None,
        fail: dict | None = None,
    ) -> None:
        self.retriever = retriever
        self.cov, self.con, self.exp = cov or coverage(), con or consistency(), exp or exposure()
        self.retrieve = retrieve
        self.fail = fail or {}
        self.calls = 0
        self.last_claim_file = ""

    async def judge(self, claim_file: str) -> Judgments:
        self.calls += 1
        self.last_claim_file = claim_file
        log = RetrievalLog()
        ids = (
            self.retrieve(self.cov) if self.retrieve else self.cov.applicable_clause_ids + self.cov.exclusion_clause_ids
        )
        for clause_id in ids:
            log.add(clause_id, [h for h in self.retriever.search(clause_id, top_k=8) if h.clause_id == clause_id])

        def outcome(name, judgment):
            if name in self.fail:
                return JudgmentOutcome(name, None, self.fail[name])
            return JudgmentOutcome(name, judgment)

        return Judgments(
            outcome("coverage", self.cov), outcome("consistency", self.con), outcome("exposure", self.exp), log
        )


def gold_scripted_provider(case: dict, retriever: ClauseRetriever) -> ScriptedProvider:
    """Judgments a correct analyst would give for an eval case, derived from its gold label.
    Used to prove the pipeline and scorer can produce every outcome; NOT model evidence."""
    exp_ = case["expected"]
    outcome = exp_.get("outcome")
    clauses = exp_.get("must_cite_clauses", [])
    docs = exp_.get("must_cite_docs", [])
    evidence = [EvidenceCitation(doc_id=d, excerpt=excerpt_of(case, d)) for d in docs]

    cov = coverage("COVERED", applicable=clauses or ["PM-2.1"], evidence=evidence)
    con = consistency()
    exp = exposure()
    if outcome == "DENY":
        cov = coverage("NOT_COVERED", applicable=[], exclusions=clauses, evidence=evidence)
    elif outcome == "REFER_SIU" and len(docs) >= 2:
        con = consistency("INCONSISTENT", [Inconsistency(description="conflict", conflicting_evidence=evidence)])
        cov = coverage("COVERED", applicable=[c for c in clauses if c != "PM-5.2"] or ["PM-2.1"], evidence=[])
    elif outcome == "ESCALATE":
        reason = {"INJURY": "INJURY", "TOTAL_LOSS": "TOTAL_LOSS"}.get(exp_.get("escalation_reason"), "MISSING_EVIDENCE")
        exp = exposure(True, [reason], evidence)
        cov = coverage("COVERED", applicable=clauses, evidence=[])
    return ScriptedProvider(retriever, cov, con, exp)
