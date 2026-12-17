"""Role-based access control: who may do what, to which claim (ADR-023).

Two checks, both in code, both before any data is returned or any agent is built:

1. Role permission: may this role perform this action at all?
2. Record entitlement: for claim-scoped actions, may this user act on THIS claim?

| Action            | ADJUSTER        | SUPERVISOR          | AUDITOR |
|-------------------|-----------------|---------------------|---------|
| LIST_CLAIMS       | own claims      | claims in region    |    -    |
| GET_DECISION      | own claims      | claims in region    |    -    |
| CONFIRM_DECISION  | own claims only |          -          |    -    |
| READ_CLAIM        | own claims      | claims in region    |    -    |
| READ_POLICY       | own claims      | claims in region    |    -    |
| READ_DOCUMENTS    | own claims      | claims in region    |    -    |
| WRITE_DRAFT       | own claims      | claims in region    |    -    |
| READ_AUDIT        |        -        |        yes          |   yes   |

CONFIRM_DECISION is reserved for the assigned licensed adjuster: a supervisor can review
a claim in their region but the accountable decision stays with the adjuster.
Auditors see the audit trail and nothing else; they never see claim content.
"""

from __future__ import annotations

from enum import StrEnum

from claimsense.contracts.cms import Claim
from claimsense.domain.entitlement import AccessDenied, Principal, is_entitled


class Action(StrEnum):
    LIST_CLAIMS = "LIST_CLAIMS"
    GET_DECISION = "GET_DECISION"
    CONFIRM_DECISION = "CONFIRM_DECISION"
    READ_CLAIM = "READ_CLAIM"
    READ_POLICY = "READ_POLICY"
    READ_DOCUMENTS = "READ_DOCUMENTS"
    WRITE_DRAFT = "WRITE_DRAFT"
    READ_AUDIT = "READ_AUDIT"


_CLAIM_READS = {
    Action.LIST_CLAIMS,
    Action.GET_DECISION,
    Action.READ_CLAIM,
    Action.READ_POLICY,
    Action.READ_DOCUMENTS,
    Action.WRITE_DRAFT,
}

ROLE_PERMISSIONS: dict[str, frozenset[Action]] = {
    "ADJUSTER": frozenset(_CLAIM_READS | {Action.CONFIRM_DECISION}),
    "SUPERVISOR": frozenset(_CLAIM_READS | {Action.READ_AUDIT}),
    "AUDITOR": frozenset({Action.READ_AUDIT}),
}

# Actions that touch one specific claim and therefore need record-level entitlement.
CLAIM_SCOPED = frozenset(_CLAIM_READS - {Action.LIST_CLAIMS} | {Action.CONFIRM_DECISION})


def can(principal: Principal, action: Action) -> bool:
    return action in ROLE_PERMISSIONS.get(principal.role, frozenset())


def authorize(principal: Principal, action: Action, claim: Claim | None = None) -> None:
    """Raise AccessDenied unless `principal` may perform `action` (on `claim`, if claim-scoped).

    An unknown claim and a forbidden claim raise the same error, so a caller cannot
    discover which claim IDs exist.
    """
    if not can(principal, action):
        raise AccessDenied(f"role {principal.role} may not {action}")
    if action not in CLAIM_SCOPED:
        return
    if claim is None:
        raise AccessDenied("claim not found or not entitled")
    if action is Action.CONFIRM_DECISION:
        if claim.assigned_adjuster != principal.user_id:
            raise AccessDenied("only the assigned adjuster may confirm or override")
        return
    if not is_entitled(principal, claim):
        raise AccessDenied("claim not assigned to user and not in supervisor region")


def visible_claims(principal: Principal, claims: list[Claim]) -> list[Claim]:
    """The subset of `claims` this principal may list."""
    if not can(principal, Action.LIST_CLAIMS):
        raise AccessDenied(f"role {principal.role} may not {Action.LIST_CLAIMS}")
    return [c for c in claims if is_entitled(principal, c)]
