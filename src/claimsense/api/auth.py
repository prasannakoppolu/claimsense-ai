"""Bearer-token authentication (ADR-016).

Milestone 3 verifies HS256 tokens signed with a local secret (minted by
scripts/mint_token.py for the synthetic users). Milestone 4 replaces the key
source with Cognito's JWKS (RS256); the Principal it produces is unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt

from claimsense.config import Settings
from claimsense.domain.entitlement import Principal

_ROLES = {"ADJUSTER", "SUPERVISOR"}


class AuthenticationError(Exception):
    """Missing, malformed, expired or wrongly-signed token."""


def principal_from_token(token: str, settings: Settings) -> Principal:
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
    if role not in _ROLES:
        raise AuthenticationError("token has no valid role")
    return Principal(user_id=claims["sub"], role=role, regions=frozenset(claims.get("regions", [])))


def mint_token(user_id: str, role: str, regions: list[str], settings: Settings, ttl_minutes: int = 60) -> str:
    """Local development helper. Never used by the API itself."""
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": user_id,
            "role": role,
            "regions": regions,
            "aud": settings.jwt_audience,
            "iss": settings.jwt_issuer,
            "iat": now,
            "exp": now + timedelta(minutes=ttl_minutes),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
