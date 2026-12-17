"""Bearer tokens for users and for services (ADR-016, ADR-022).

Two kinds of token, signed with different secrets so one can never stand in for the other:

    user token     sub=ADJ-101, role, regions, scope    aud=claimsense-api
                   Issued to a person. Accepted by the co-pilot API, the MCP endpoint,
                   and (forwarded on-behalf-of the user) by the data access boundary.

    service token  sub=svc:copilot-api, role=SERVICE    aud=claimsense-data-access
                   Minted by the co-pilot API for each call to the data access boundary.

Milestone 4 signs with local HS256 secrets. In production the user key source becomes
Cognito's JWKS (RS256) and the service secret lives in Secrets Manager; the Principal
that the rest of the code sees does not change.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt

from claimsense.config import Settings
from claimsense.domain.entitlement import Principal

ROLES = frozenset({"ADJUSTER", "SUPERVISOR", "AUDITOR"})

# OAuth-style scopes carried in user tokens. Coarse gate; record-level rules live in rbac.py.
ROLE_SCOPES: dict[str, tuple[str, ...]] = {
    "ADJUSTER": ("claims:read", "claims:decide"),
    "SUPERVISOR": ("claims:read", "claims:decide", "audit:read"),
    "AUDITOR": ("audit:read",),
}


class AuthenticationError(Exception):
    """Missing, malformed, expired or wrongly-signed token."""


# ------------------------------------------------------------------------------ users


def mint_user_token(user_id: str, role: str, regions: list[str], settings: Settings, ttl_minutes: int = 60) -> str:
    """Local development and test helper. The API never mints user tokens."""
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "role": role,
        "regions": regions,
        "scope": " ".join(ROLE_SCOPES.get(role, ())),
        "aud": settings.jwt_audience,
        "iss": settings.jwt_issuer,
        "iat": now,
        "exp": now + timedelta(minutes=ttl_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def principal_from_user_token(token: str, settings: Settings) -> Principal:
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError(str(exc)) from exc
    role = claims.get("role")
    if role not in ROLES:
        raise AuthenticationError("token has no valid role")
    return Principal(user_id=claims["sub"], role=role, regions=frozenset(claims.get("regions", [])), token=token)


def scopes_of(token: str, settings: Settings) -> list[str]:
    """Scopes of an already-verified user token."""
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], audience=settings.jwt_audience)
    return str(claims.get("scope", "")).split()


def unverified_subject(token: str | None) -> str | None:
    """Best-effort `sub` from a token that FAILED verification, for the audit trail only.

    Never used to make an access decision.
    """
    if not token:
        return None
    try:
        sub = jwt.decode(token, options={"verify_signature": False}).get("sub")
        return str(sub)[:64] if sub else None
    except jwt.PyJWTError:
        return None


# --------------------------------------------------------------------------- services


def mint_service_token(settings: Settings, ttl_seconds: int = 120) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": f"svc:{settings.service_name}",
        "role": "SERVICE",
        "aud": settings.data_access_audience,
        "iss": settings.jwt_issuer,
        "iat": now,
        "exp": now + timedelta(seconds=ttl_seconds),
    }
    return jwt.encode(claims, settings.service_jwt_secret, algorithm="HS256")


def verify_service_token(token: str, settings: Settings) -> str:
    """Return the calling service's identity, e.g. 'svc:copilot-api'."""
    try:
        claims = jwt.decode(
            token,
            settings.service_jwt_secret,
            algorithms=["HS256"],
            audience=settings.data_access_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"service token: {exc}") from exc
    if claims.get("role") != "SERVICE" or not str(claims["sub"]).startswith("svc:"):
        raise AuthenticationError("service token: not a service identity")
    return str(claims["sub"])
