"""RBAC matrix (security/rbac.py) and the hash-chained audit trail (data/audit.py)."""

import json

import pytest

from claimsense.contracts.cms import Claim
from claimsense.data.audit import InMemoryAuditLog, read_jsonl, verify_chain
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.security.rbac import CLAIM_SCOPED, Action, authorize, can

ADJ_101 = Principal("ADJ-101", "ADJUSTER", frozenset({"CENTRAL"}))
ADJ_202 = Principal("ADJ-202", "ADJUSTER", frozenset({"CENTRAL"}))
SUP_CENTRAL = Principal("SUP-900", "SUPERVISOR", frozenset({"CENTRAL"}))
SUP_NORTH = Principal("SUP-901", "SUPERVISOR", frozenset({"NORTH"}))
AUDITOR = Principal("AUD-500", "AUDITOR", frozenset())


@pytest.fixture
def claim(cases) -> Claim:
    return Claim.model_validate(cases["EC-001"]["fixtures"]["claim"])  # assigned to ADJ-101, CENTRAL


# ------------------------------------------------------------------------- RBAC


@pytest.mark.parametrize(
    ("principal", "action", "allowed"),
    [
        (ADJ_101, Action.GET_DECISION, True),
        (ADJ_101, Action.READ_DOCUMENTS, True),
        (ADJ_101, Action.CONFIRM_DECISION, True),
        (ADJ_101, Action.READ_AUDIT, False),
        (ADJ_202, Action.GET_DECISION, False),  # same role, not assigned
        (ADJ_202, Action.READ_CLAIM, False),
        (ADJ_202, Action.CONFIRM_DECISION, False),
        (SUP_CENTRAL, Action.GET_DECISION, True),  # in region
        (SUP_CENTRAL, Action.CONFIRM_DECISION, False),  # the decision stays with the adjuster
        (SUP_CENTRAL, Action.READ_AUDIT, True),
        (SUP_NORTH, Action.GET_DECISION, False),  # outside region
        (AUDITOR, Action.READ_AUDIT, True),
        (AUDITOR, Action.READ_CLAIM, False),  # auditors never see claim content
        (AUDITOR, Action.GET_DECISION, False),
    ],
)
def test_rbac_matrix(principal, action, allowed, claim):
    target = claim if action in CLAIM_SCOPED else None
    if allowed:
        authorize(principal, action, target)
    else:
        with pytest.raises(AccessDenied):
            authorize(principal, action, target)


def test_every_role_has_a_defined_permission_set():
    for role in ("ADJUSTER", "SUPERVISOR", "AUDITOR"):
        assert any(can(Principal("X", role, frozenset()), a) for a in Action)


def test_unknown_role_has_no_permissions(claim):
    with pytest.raises(AccessDenied):
        authorize(Principal("ADJ-999", "INTERN", frozenset({"CENTRAL"})), Action.READ_CLAIM, claim)  # type: ignore[arg-type]


def test_missing_claim_is_refused_like_a_forbidden_one():
    with pytest.raises(AccessDenied, match="not found or not entitled"):
        authorize(ADJ_101, Action.READ_CLAIM, None)


# ------------------------------------------------------------------------ audit


def _fill(log: InMemoryAuditLog) -> None:
    log.record(user_id="ADJ-101", action="GET_DECISION", resource="CLM-1001", result="GRANTED", correlation_id="c1")
    log.record(
        user_id="ADJ-202",
        action="GET_DECISION",
        resource="CLM-1001",
        result="DENIED",
        correlation_id="c2",
        reason="not entitled",
    )
    log.record(user_id="anonymous", action="AUTHENTICATE", resource="POST /x", result="DENIED", correlation_id="c3")


def test_every_record_carries_user_action_resource_and_chain():
    log = InMemoryAuditLog()
    _fill(log)
    records = log.records()
    assert all(r.user_id and r.action and r.resource and r.correlation_id for r in records)
    assert verify_chain(records) == []
    assert records[1].prev_hash == records[0].record_hash


def test_editing_a_record_breaks_the_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    _fill(InMemoryAuditLog(path))
    lines = path.read_text().splitlines()
    tampered = json.loads(lines[1])
    tampered["result"] = "GRANTED"  # someone tries to hide a refusal
    lines[1] = json.dumps(tampered)
    path.write_text("\n".join(lines) + "\n")
    assert any("changed after writing" in p for p in verify_chain(read_jsonl(path)))


def test_deleting_a_record_breaks_the_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    _fill(InMemoryAuditLog(path))
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert any("prev_hash" in p for p in verify_chain(read_jsonl(path)))


def test_chain_continues_across_a_restart(tmp_path):
    path = tmp_path / "audit.jsonl"
    _fill(InMemoryAuditLog(path))
    InMemoryAuditLog(path).record(
        user_id="ADJ-101", action="LIST_CLAIMS", resource="claims", result="GRANTED", correlation_id="c4"
    )
    assert verify_chain(read_jsonl(path)) == []
