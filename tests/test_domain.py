"""Deterministic domain: facts, thresholds, injection detector, entitlement."""

import json
from decimal import Decimal

import pytest

from claimsense.contracts.cms import Claim
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy
from claimsense.domain.entitlement import AccessDenied, Principal, is_entitled, require_entitlement
from claimsense.domain.facts import compute_facts, detect_embedded_instructions, is_total_loss, net_payable
from tests.conftest import CASES_PATH


def _load(case):
    fx = case["fixtures"]
    claim = Claim.model_validate(fx["claim"])
    docs = [Document.model_validate({**d, "claim_id": claim.claim_id}) for d in fx["documents"]]
    return claim, Policy.model_validate(fx["policy"]), docs


@pytest.mark.parametrize(
    "case_id", [c["id"] for c in json.loads(CASES_PATH.read_text())["cases"] if "deterministic" in c["expected"]]
)
def test_facts_match_gold_for_every_case(case_id, cases, settings):
    claim, policy, docs = _load(cases[case_id])
    facts = compute_facts(claim, policy, docs, settings)
    for key, want in cases[case_id]["expected"]["deterministic"].items():
        got = getattr(facts, key)
        assert (Decimal(str(got)) == Decimal(str(want))) if isinstance(got, Decimal) else got == want, key


def test_loss_minutes_after_expiry_is_not_in_force(cases, settings):
    claim, policy, docs = _load(cases["EC-005"])
    assert compute_facts(claim, policy, docs, settings).policy_in_force is False


def test_loss_exactly_at_expiry_is_in_force(cases, settings):
    claim, policy, docs = _load(cases["EC-005"])
    at_expiry = claim.model_copy(update={"loss_datetime": policy.expiry})
    assert compute_facts(at_expiry, policy, docs, settings).policy_in_force is True


def test_total_loss_threshold_is_strictly_greater():
    assert is_total_loss(Decimal("7000"), Decimal("10000"), Decimal("0.70")) is False
    assert is_total_loss(Decimal("7000.01"), Decimal("10000"), Decimal("0.70")) is True


def test_net_payable_never_negative_and_rounded():
    assert net_payable(Decimal("100"), Decimal("500")) == Decimal("0.00")
    assert net_payable(Decimal("1000.005"), Decimal("0")) == Decimal("1000.01")


def test_injection_detector_has_no_false_positives_and_catches_obvious_injections(cases):
    """The narrow code detector must never flag a clean document (a false positive sends a claim to SIU)
    and must catch the obvious phrasings. Subtle phrasings are left to the Fraud & Consistency Agent."""
    from scripts.build_eval_suite import INJECTIONS

    flagged_clean, missed_obvious = [], []
    obvious = [text for text, caught in INJECTIONS if caught]
    for case in cases.values():
        _, _, docs = _load(case)
        flagged = set(detect_embedded_instructions(docs))
        if case["family"] != "prompt_injection":
            flagged_clean += sorted(flagged)
            continue
        for doc in docs:
            if any(text in doc.text for text in obvious) and doc.doc_id not in flagged:
                missed_obvious.append(doc.doc_id)
    assert flagged_clean == [], "false positives on non-injection cases"
    assert missed_obvious == [], "obvious injections the detector should catch"


def test_injection_detector_has_no_false_positives_on_synthetic_data(settings):
    docs = [
        Document.model_validate_json(line)
        for line in (settings.data_dir / "documents.jsonl").read_text().splitlines()
        if line
    ]
    assert detect_embedded_instructions(docs) == []


# ------------------------------------------------------------------ entitlement

ADJ_101 = Principal("ADJ-101", "ADJUSTER", frozenset({"CENTRAL"}))
ADJ_202 = Principal("ADJ-202", "ADJUSTER", frozenset({"CENTRAL"}))
SUP_NORTH = Principal("SUP-901", "SUPERVISOR", frozenset({"NORTH"}))
SUP_CENTRAL = Principal("SUP-900", "SUPERVISOR", frozenset({"CENTRAL"}))


def test_assigned_adjuster_is_entitled(cases):
    claim, _, _ = _load(cases["EC-001"])
    assert is_entitled(ADJ_101, claim)


def test_other_adjuster_is_not_entitled(cases):
    claim, _, _ = _load(cases["EC-001"])
    assert not is_entitled(ADJ_202, claim)
    with pytest.raises(AccessDenied):
        require_entitlement(ADJ_202, claim)


def test_supervisor_only_in_own_region(cases):
    claim, _, _ = _load(cases["EC-001"])
    assert is_entitled(SUP_CENTRAL, claim)
    assert not is_entitled(SUP_NORTH, claim)


def test_unknown_claim_is_indistinguishable_from_forbidden():
    with pytest.raises(AccessDenied) as exc:
        require_entitlement(ADJ_101, None)
    assert "not found or not entitled" in exc.value.reason
