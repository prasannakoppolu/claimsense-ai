"""Contract tests: the eval fixtures and the synthetic dataset must satisfy the typed contracts."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from claimsense.contracts.cms import AdjusterDecisionWrite, Claim
from claimsense.contracts.decision import DecisionResponse, PolicyCoverageJudgment
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy, WordingExport

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "evals/cases.json").read_text())["cases"]
SYN = ROOT / "data/synthetic"


def jsonl(name):
    return [json.loads(line) for line in (SYN / name).read_text().splitlines() if line]


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_eval_fixtures_match_contracts(case):
    fx = case["fixtures"]
    Claim.model_validate(fx["claim"])
    Policy.model_validate(fx["policy"])
    for d in fx["documents"]:
        Document.model_validate({**d, "claim_id": fx["claim"]["claim_id"]})


def test_clause_corpus_matches_contract():
    WordingExport.model_validate_json((ROOT / "evals/fixtures/policy_clauses.json").read_text())


def test_synthetic_dataset_is_consistent():
    policies = {p["policy_id"]: Policy.model_validate(p) for p in jsonl("policies.jsonl")}
    claims = [Claim.model_validate(c) for c in jsonl("claims.jsonl")]
    docs = [Document.model_validate(d) for d in jsonl("documents.jsonl")]
    assert len(claims) >= 50
    assert all(c.policy_id in policies for c in claims), "every claim references a known policy"
    assert {d.claim_id for d in docs} == {c.claim_id for c in claims}, "every claim has documents"
    eval_ids = {c["fixtures"]["claim"]["claim_id"] for c in CASES}
    assert not eval_ids & {c.claim_id for c in claims}, "synthetic IDs must not collide with eval IDs"


def test_money_is_never_float():
    c = Claim.model_validate(CASES[0]["fixtures"]["claim"])
    assert type(c.repair_estimate_total).__name__ == "Decimal"


def test_override_requires_reason():
    with pytest.raises(ValidationError):
        AdjusterDecisionWrite(
            confirmation_id=uuid4(),
            claim_id="CLM-1001",
            draft_id=uuid4(),
            adjuster_id="ADJ-101",
            action="OVERRIDE",
            final_outcome="DENY",
            decided_at="2026-12-03T10:00:00",
        )


def test_response_always_requires_adjuster():
    field = DecisionResponse.model_fields["requires_adjuster_confirmation"]
    assert field.default is True
    with pytest.raises(ValidationError):
        DecisionResponse.model_validate({"requires_adjuster_confirmation": False})


def test_unknown_fields_rejected():
    bad = {**CASES[0]["fixtures"]["claim"], "ssn": "000-00-0000"}
    with pytest.raises(ValidationError):
        Claim.model_validate(bad)


def test_agent_output_schemas_are_strict():
    schema = PolicyCoverageJudgment.model_json_schema()
    assert schema.get("additionalProperties") is False
    assert set(schema["required"]) == set(schema["properties"]), "strict mode needs every field required"


def test_fallback_can_only_escalate_and_model_verdict_needs_judgments():
    from datetime import UTC, datetime
    from decimal import Decimal

    from claimsense.contracts.decision import DecisionResponse, DeterministicFacts

    facts = DeterministicFacts(
        policy_in_force=True,
        deductible_applied=Decimal(500),
        net_payable_if_covered=Decimal(1),
        total_loss=False,
        exceeds_authority=False,
        injury_flag=False,
        authority_limit=Decimal(15000),
        total_loss_ratio=0.7,
    )
    base = dict(
        claim_id="CLM-1001",
        run_id=uuid4(),
        requested_by="ADJ-101",
        deterministic=facts,
        judgments=[],
        reasoning_summary="x",
        draft_id=uuid4(),
        created_at=datetime.now(UTC),
        latency_ms=1,
    )
    fallback = {"kind": "deterministic_fallback", "rule": "r", "fallback_reason": "timeout"}
    with pytest.raises(ValidationError, match="must escalate"):
        DecisionResponse(**base, outcome="APPROVE", basis=fallback)
    assert DecisionResponse(**base, outcome="ESCALATE", basis=fallback).outcome_source == "deterministic_fallback"

    verdict = {
        "kind": "model_verdict",
        "rule": "r",
        "model_id": "m",
        "prompt_version": "p",
        "deciding_dimensions": ["policy_coverage"],
    }
    with pytest.raises(ValidationError, match="needs the judgments"):
        DecisionResponse(**base, outcome="APPROVE", basis=verdict)
