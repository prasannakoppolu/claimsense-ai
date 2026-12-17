"""The Gate: one place where every boundary call is authorised and audited.

Routes and MCP tools never return data without passing through `Gate.allow`, which
records GRANTED or DENIED with user, action and resource before anything else happens.
"""

from __future__ import annotations

from dataclasses import dataclass

from claimsense.contracts.cms import Claim
from claimsense.data.audit import AuditLog, Layer
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.security.rbac import Action, authorize


@dataclass(frozen=True)
class Caller:
    """Who is calling: the human principal, and the service in between (if any)."""

    principal: Principal
    service: str | None  # e.g. "svc:copilot-api"; None for direct MCP clients
    correlation_id: str
    layer: Layer


class Gate:
    def __init__(self, audit: AuditLog) -> None:
        self.audit = audit

    def allow(self, caller: Caller, action: Action, resource: str, claim: Claim | None = None) -> None:
        """Authorise or raise AccessDenied. Either way, write the audit record first."""
        try:
            authorize(caller.principal, action, claim)
        except AccessDenied as denied:
            self._record(caller, action, resource, "DENIED", denied.reason)
            raise
        self._record(caller, action, resource, "GRANTED", None)

    def denied(self, caller: Caller, action: Action, resource: str, reason: str) -> AccessDenied:
        """Record a refusal decided outside `authorize` (e.g. body/user mismatch) and return the error."""
        self._record(caller, action, resource, "DENIED", reason)
        return AccessDenied(reason)

    def _record(self, caller: Caller, action: Action, resource: str, result: str, reason: str | None) -> None:
        self.audit.record(
            user_id=caller.principal.user_id,
            caller=caller.service,
            action=action.value,
            resource=resource,
            result=result,
            reason=reason,
            correlation_id=caller.correlation_id,
            layer=caller.layer,
        )
