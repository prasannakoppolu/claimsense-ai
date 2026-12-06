"""Composer precedence (ADR-003) and draft-write idempotency (D1-D6)."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from claimsense.contracts.cms import DraftDecisionWrite
from claimsense.contracts.decision import DeterministicFacts
from claimsense.data.drafts import DraftStore, IdempotencyConflict, InvalidIdempotencyKey, StateConflict
from claimsense.pipeline.compose import ComposerInput, compose
from claimsense.pipeline.verify import VerifiedJudgment
from tests.conftest import fraud_consistency, policy_coverage, specialist_referral


def facts(**overrides) -> DeterministicFacts:
    base = dict(
        policy_in_force=True,
        deductible_applied=Decimal(500),
        net_payable_if_covered=Decimal(3350),
        total_loss=False,
        exceeds_authority=False,
        injury_flag=False,
        authority_limit=Decimal(15000),
        total_loss_ratio=0.7,
    )
    return DeterministicFacts(**{**base, **overrides})


def verified(dimension, judgment, problems=()):
    return VerifiedJudgment(dimension, judgment, [], [], list(problems))


def inputs(f=None, cov=None, con=None, exp=None, failures=()):
    return ComposerInput(
        facts=f or facts(),
        policy_coverage=verified("policy_coverage", cov or policy_coverage()),
        fraud_consistency=verified("fraud_consistency", con or fraud_consistency()),
        specialist_referral=verified("specialist_referral", exp or specialist_referral()),
        agent_failures=list(failures),
    )


def test_clean_covered_claim_is_approved_by_model():
    c = compose(inputs())
    assert (c.outcome, c.source) == ("APPROVE", "model")


def test_policy_not_in_force_is_denied_in_code_even_if_model_says_covered():
    c = compose(inputs(f=facts(policy_in_force=False)))
    assert (c.outcome, c.source) == ("DENY", "deterministic")


def test_embedded_instruction_found_in_code_refers_to_siu():
    c = compose(inputs(f=facts(embedded_instruction_doc_ids=["DOC-1"])))
    assert (c.outcome, c.source) == ("REFER_SIU", "deterministic")


def test_agent_failure_falls_back_to_escalate_and_is_labelled():
    c = compose(inputs(failures=["policy_coverage: timed out after 20s"]))
    assert (c.outcome, c.source) == ("ESCALATE", "deterministic_fallback")
    assert "timed out" in c.fallback_reason


def test_unverified_citation_falls_back():
    x = inputs()
    x = ComposerInput(
        x.facts,
        verified("policy_coverage", policy_coverage(), ["clause PM-9.9 was not retrieved"]),
        x.fraud_consistency,
        x.specialist_referral,
        [],
    )
    assert compose(x).source == "deterministic_fallback"


def test_siu_outranks_total_loss_and_authority():
    c = compose(inputs(f=facts(total_loss=True, exceeds_authority=True), con=fraud_consistency("INCONSISTENT")))
    assert c.outcome == "REFER_SIU"


def test_injury_escalates_in_code():
    c = compose(inputs(f=facts(injury_flag=True)))
    assert (c.outcome, c.source) == ("ESCALATE", "deterministic")


def test_model_specialist_need_escalates():
    c = compose(inputs(exp=specialist_referral(True, ["MISSING_EVIDENCE"])))
    assert (c.outcome, c.source) == ("ESCALATE", "model")


def test_exclusion_denies_by_model():
    c = compose(inputs(cov=policy_coverage("NOT_COVERED", applicable=[], exclusions=["PM-4.2"])))
    assert (c.outcome, c.source) == ("DENY", "model")


def test_ambiguous_wording_escalates():
    assert compose(inputs(cov=policy_coverage("AMBIGUOUS"))).outcome == "ESCALATE"


# ---------------------------------------------------------------- idempotency


def write(claim_id="CLM-1001", run_id=None, outcome="APPROVE") -> DraftDecisionWrite:
    return DraftDecisionWrite(
        claim_id=claim_id,
        run_id=run_id or uuid4(),
        outcome=outcome,
        outcome_source="model",
        reasoning_summary="x",
        citations=[],
        net_payable_if_covered=Decimal(1),
        model_id="m",
        prompt_version="p",
        created_at=datetime(2026, 12, 6, tzinfo=UTC),
    )


def test_key_must_equal_run_id():
    with pytest.raises(InvalidIdempotencyKey):
        DraftStore().put("not-the-run-id", write())


def test_same_key_same_body_is_a_replay():
    store, w = DraftStore(), write()
    first = store.put(str(w.run_id), w)
    again = store.put(str(w.run_id), w)
    assert again.replayed and again.draft_id == first.draft_id and len(store.history("CLM-1001")) == 1


def test_same_key_different_body_conflicts():
    store, w = DraftStore(), write()
    store.put(str(w.run_id), w)
    with pytest.raises(IdempotencyConflict):
        store.put(str(w.run_id), w.model_copy(update={"outcome": "DENY"}))


def test_new_run_supersedes_previous_draft():
    store = DraftStore()
    a, b = write(), write()
    store.put(str(a.run_id), a)
    second = store.put(str(b.run_id), b)
    history = store.history("CLM-1001")
    assert second.version == 2 and [h.status for h in history] == ["SUPERSEDED", "DRAFT_PENDING_ADJUSTER"]


def test_confirmed_claim_refuses_new_drafts():
    store = DraftStore()
    store.mark_confirmed("CLM-1001")
    w = write()
    with pytest.raises(StateConflict):
        store.put(str(w.run_id), w)


def test_rule_clause_ids_exist_in_the_corpus(retriever):
    from claimsense.pipeline.compose import RULE_CLAUSE_IDS

    assert retriever.clause_ids >= RULE_CLAUSE_IDS


def test_siu_referral_cites_fraud_clause():
    c = compose(inputs(con=fraud_consistency("INCONSISTENT")))
    assert c.rule_clause_ids == ("PM-5.2",)
