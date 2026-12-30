"""Runtime configuration, read once from environment variables.

Business thresholds live here (not in prompts) because they are deterministic
inputs to code (ADR-001). Every value has a safe default for local development.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    # Business rules (charter assumptions A1, A2)
    authority_limit: Decimal = Decimal("15000")
    total_loss_ratio: Decimal = Decimal("0.70")

    # Model configuration (ADR-011: pinned, recorded on every decision)
    model_id: str = "gpt-6.2-sol"
    prompt_version: str = "m3-1"
    agent_timeout_s: float = 20.0
    retrieval_top_k: int = 8

    # Data locations
    data_dir: Path = REPO_ROOT / "data" / "synthetic"
    clause_corpus_path: Path = REPO_ROOT / "evals" / "fixtures" / "policy_clauses.json"
    audit_log_path: Path | None = None  # None = keep audit records in memory only

    # Authentication (ADR-016, ADR-033). "dev": HS256 tokens signed with jwt_secret (local, tests, CI).
    # "cognito": RS256 access tokens from an Amazon Cognito user pool, verified against its JWKS.
    auth_mode: str = "dev"
    jwt_secret: str = field(default="dev-only-insecure-secret-change-me-000", repr=False)
    jwt_audience: str = "claimsense-api"
    jwt_issuer: str = "claimsense-local"
    cognito_issuer: str | None = None  # https://cognito-idp.<region>.amazonaws.com/<user pool id>
    cognito_client_id: str | None = None  # the app client the access token must have been issued to

    # Data access boundary (ADR-022). None = serve the synthetic systems in-process (tests, local dev).
    data_access_url: str | None = None
    data_access_timeout_s: float = 5.0
    data_access_audience: str = "claimsense-data-access"
    service_name: str = "copilot-api"
    service_jwt_secret: str = field(default="dev-only-insecure-service-secret-change-me", repr=False)
    mcp_public_url: str = "http://localhost:8001/mcp"

    # Machine credential Prometheus presents to scrape /metrics (ADR-026).
    metrics_token: str = field(default="dev-only-metrics-scrape-token", repr=False)

    def __post_init__(self) -> None:
        if self.auth_mode not in {"dev", "cognito"}:
            raise ValueError(f"CLAIMSENSE_AUTH_MODE must be dev or cognito, got {self.auth_mode!r}")
        if self.auth_mode == "cognito" and not (self.cognito_issuer and self.cognito_client_id):
            raise ValueError("cognito auth needs CLAIMSENSE_COGNITO_ISSUER and CLAIMSENSE_COGNITO_CLIENT_ID")

    @classmethod
    def from_env(cls) -> Settings:
        audit = _env("CLAIMSENSE_AUDIT_LOG", "")
        return cls(
            authority_limit=Decimal(_env("CLAIMSENSE_AUTHORITY_LIMIT", "15000")),
            total_loss_ratio=Decimal(_env("CLAIMSENSE_TOTAL_LOSS_RATIO", "0.70")),
            model_id=_env("CLAIMSENSE_MODEL_ID", "gpt-6.2-sol"),
            prompt_version=_env("CLAIMSENSE_PROMPT_VERSION", "m3-1"),
            agent_timeout_s=float(_env("CLAIMSENSE_AGENT_TIMEOUT_S", "20")),
            retrieval_top_k=int(_env("CLAIMSENSE_RETRIEVAL_TOP_K", "8")),
            data_dir=Path(_env("CLAIMSENSE_DATA_DIR", str(REPO_ROOT / "data" / "synthetic"))),
            clause_corpus_path=Path(
                _env("CLAIMSENSE_CLAUSE_CORPUS", str(REPO_ROOT / "evals" / "fixtures" / "policy_clauses.json"))
            ),
            audit_log_path=Path(audit) if audit else None,
            auth_mode=_env("CLAIMSENSE_AUTH_MODE", "dev"),
            cognito_issuer=_env("CLAIMSENSE_COGNITO_ISSUER", "") or None,
            cognito_client_id=_env("CLAIMSENSE_COGNITO_CLIENT_ID", "") or None,
            jwt_secret=_env("CLAIMSENSE_JWT_SECRET", "dev-only-insecure-secret-change-me-000"),
            jwt_audience=_env("CLAIMSENSE_JWT_AUDIENCE", "claimsense-api"),
            jwt_issuer=_env("CLAIMSENSE_JWT_ISSUER", "claimsense-local"),
            data_access_url=_env("CLAIMSENSE_DATA_ACCESS_URL", "") or None,
            data_access_timeout_s=float(_env("CLAIMSENSE_DATA_ACCESS_TIMEOUT_S", "5")),
            data_access_audience=_env("CLAIMSENSE_DATA_ACCESS_AUDIENCE", "claimsense-data-access"),
            service_name=_env("CLAIMSENSE_SERVICE_NAME", "copilot-api"),
            service_jwt_secret=_env("CLAIMSENSE_SERVICE_JWT_SECRET", "dev-only-insecure-service-secret-change-me"),
            mcp_public_url=_env("CLAIMSENSE_MCP_PUBLIC_URL", "http://localhost:8001/mcp"),
            metrics_token=_env("CLAIMSENSE_METRICS_TOKEN", "dev-only-metrics-scrape-token"),
        )
