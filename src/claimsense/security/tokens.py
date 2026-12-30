"""Bearer tokens for users and for services (ADR-016, ADR-022).

Two kinds of token, signed with different secrets so one can never stand in for the other:

    user token     sub=ADJ-101, role, regions, scope    aud=claimsense-api
                   Issued to a person. Accepted by the co-pilot API, the MCP endpoint,
                   and (forwarded on-behalf-of the user) by the data access boundary.

    service token  sub=svc:copilot-api, role=SERVICE    aud=claimsense-data-access
                   Minted by the co-pilot API for each call to the data access boundary.

User tokens come from one of two sources, chosen by Settings.auth_mode (ADR-033):

    dev       HS256, signed with a local secret. Local runs, tests and CI.
    cognito   RS256 access tokens from an Amazon Cognito user pool (the deployed system),
              verified against the pool's published keys (JWKS). Role and regions come from
              the user's groups: exactly one "role-<ROLE>" group, any number of "region-<REGION>".

Only the algorithm of the configured mode is accepted, so a token of one kind can never pass
as the other. The service secret lives in Secrets Manager on AWS. Either way the Principal
that the rest of the code sees is the same.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from jwt import PyJWKClient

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
    if settings.auth_mode == "cognito":
        return principal_from_cognito_token(token, settings)
    return _principal_from_dev_token(token, settings)


def _principal_from_dev_token(token: str, settings: Settings) -> Principal:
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
    if settings.auth_mode == "cognito":  # Cognito access tokens carry OAuth scopes, not ours: derive from the role
        return list(ROLE_SCOPES.get(principal_from_cognito_token(token, settings).role, ()))
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], audience=settings.jwt_audience)
    return str(claims.get("scope", "")).split()


# ---------------------------------------------------------------------------- cognito

ROLE_GROUP_PREFIX = "role-"
REGION_GROUP_PREFIX = "region-"
_jwks_clients: dict[str, PyJWKClient] = {}


def _cognito_signing_key(token: str, settings: Settings):
    """The user pool's public key named by the token's `kid`, fetched once and cached."""
    url = f"{settings.cognito_issuer}/.well-known/jwks.json"
    client = _jwks_clients.get(url)
    if client is None:
        client = _jwks_clients[url] = PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5)
    return client.get_signing_key_from_jwt(token).key


def principal_from_cognito_token(token: str, settings: Settings) -> Principal:
    """Verify a Cognito ACCESS token: RS256 signature from the pool's JWKS, issuer, expiry,
    token_use=access and the app client it was issued to. Groups give role and regions."""
    try:
        if jwt.get_unverified_header(token).get("alg") != "RS256":
            raise AuthenticationError("token is not RS256")
        claims = jwt.decode(
            token,
            _cognito_signing_key(token, settings),
            algorithms=["RS256"],
            issuer=settings.cognito_issuer,
            options={"require": ["exp", "iss", "token_use", "client_id", "username"], "verify_aud": False},
        )
    except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
        raise AuthenticationError(str(exc)) from exc
    if claims["token_use"] != "access":
        raise AuthenticationError("an access token is required (got an ID token)")
    if claims["client_id"] != settings.cognito_client_id:
        raise AuthenticationError("token was issued to a different app client")
    groups = [str(g) for g in claims.get("cognito:groups", [])]
    roles = [g.removeprefix(ROLE_GROUP_PREFIX) for g in groups if g.startswith(ROLE_GROUP_PREFIX)]
    if len(roles) != 1 or roles[0] not in ROLES:
        raise AuthenticationError(
            "user must be in exactly one role group (role-ADJUSTER, role-SUPERVISOR, role-AUDITOR)"
        )
    regions = frozenset(g.removeprefix(REGION_GROUP_PREFIX) for g in groups if g.startswith(REGION_GROUP_PREFIX))
    return Principal(user_id=str(claims["username"]), role=roles[0], regions=regions, token=token)


def unverified_subject(token: str | None) -> str | None:
    """Best-effort `sub` from a token that FAILED verification, for the audit trail only.

    Never used to make an access decision.
    """
    if not token:
        return None
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
        sub = claims.get("username") or claims.get("sub")  # Cognito's sub is a UUID; its username is the user ID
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
