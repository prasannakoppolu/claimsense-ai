"""Who may see which claim. Pure functions, evaluated before any agent exists (ADR-002)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from claimsense.contracts.cms import Claim

Role = Literal["ADJUSTER", "SUPERVISOR", "AUDITOR"]


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. Built only from a verified token, never from request text."""

    user_id: str
    role: Role
    regions: frozenset[str]
    # The verified bearer token, forwarded on-behalf-of the user to the data access boundary.
    token: str = field(default="", repr=False, compare=False)


class AccessDenied(Exception):
    """Raised when a principal may not see a claim. Carries no claim data by design."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def is_entitled(principal: Principal, claim: Claim) -> bool:
    if claim.assigned_adjuster == principal.user_id:
        return True
    return principal.role == "SUPERVISOR" and claim.region in principal.regions


def require_entitlement(principal: Principal, claim: Claim | None) -> Claim:
    """Return the claim if the principal may see it; otherwise raise AccessDenied.

    An unknown claim and a forbidden claim produce the same error, so a caller
    cannot discover which claim IDs exist.
    """
    if claim is None:
        raise AccessDenied("claim not found or not entitled")
    if not is_entitled(principal, claim):
        raise AccessDenied("claim not assigned to user and not in supervisor region")
    return claim
