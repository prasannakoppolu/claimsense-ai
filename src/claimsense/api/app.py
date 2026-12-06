"""HTTP API for the co-pilot.

Every route except /healthz requires a verified bearer token (tested in
tests/test_api.py::test_every_data_route_requires_auth). Errors use the
ErrorResponse contract, which never carries claim data.
"""

import logging
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from claimsense.agents.runner import AgentsSdkProvider
from claimsense.api.auth import AuthenticationError, principal_from_token
from claimsense.config import Settings
from claimsense.contracts.cms import ClaimList, ClaimSummary
from claimsense.contracts.common import ErrorResponse
from claimsense.contracts.decision import DecisionResponse
from claimsense.data.audit import InMemoryAuditLog
from claimsense.data.drafts import DraftStore
from claimsense.data.repository import load_synthetic_repository
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.pipeline import DecisionService
from claimsense.retrieval import load_clause_corpus

logger = logging.getLogger("claimsense.api")
_bearer = HTTPBearer(auto_error=False)


def build_default_service(settings: Settings) -> DecisionService:
    retriever = load_clause_corpus(settings.clause_corpus_path)
    return DecisionService(
        repository=load_synthetic_repository(settings.data_dir),
        provider=AgentsSdkProvider(settings.model_id, retriever, settings.agent_timeout_s, settings.retrieval_top_k),
        audit=InMemoryAuditLog(settings.audit_log_path),
        drafts=DraftStore(),
        settings=settings,
    )


def _error(status: int, code: str, message: str, correlation_id: str) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, correlation_id=correlation_id)
    return JSONResponse(status_code=status, content=body.model_dump())


def create_app(service: DecisionService | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    service = service or build_default_service(settings)

    app = FastAPI(title="ClaimSense AI co-pilot", version="0.3.0")
    app.state.service = service

    def correlation_id(x_correlation_id: Annotated[str | None, Header()] = None) -> str:
        return x_correlation_id or str(uuid4())

    def current_principal(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        cid: Annotated[str, Depends(correlation_id)],
    ) -> Principal:
        try:
            if credentials is None:
                raise AuthenticationError("missing bearer token")
            return principal_from_token(credentials.credentials, settings)
        except AuthenticationError as exc:
            service.audit.record(
                user_id="anonymous",
                action="GET_DECISION",
                resource=request.url.path,
                result="DENIED",
                reason=f"authentication failed: {exc}",
                correlation_id=cid,
            )
            raise

    @app.exception_handler(AuthenticationError)
    async def _unauthenticated(request: Request, exc: AuthenticationError) -> JSONResponse:
        return _error(
            401, "UNAUTHENTICATED", "valid bearer token required", request.headers.get("x-correlation-id", "")
        )

    @app.exception_handler(AccessDenied)
    async def _forbidden(request: Request, exc: AccessDenied) -> JSONResponse:
        return _error(403, "FORBIDDEN", "not entitled to this resource", request.headers.get("x-correlation-id", ""))

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}  # liveness only: no data, no auth

    @app.get("/claims", response_model=ClaimList)
    def list_claims(
        principal: Annotated[Principal, Depends(current_principal)],
        cid: Annotated[str, Depends(correlation_id)],
    ) -> ClaimList:
        claims = service.list_claims(principal, cid)
        return ClaimList(
            items=[
                ClaimSummary(
                    claim_id=c.claim_id, status=c.status, loss_type=c.loss_type, assigned_adjuster=c.assigned_adjuster
                )
                for c in claims
            ]
        )

    @app.post(
        "/claims/{claim_id}/decision",
        response_model=DecisionResponse,
        responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
    )
    async def decide(
        claim_id: str,
        principal: Annotated[Principal, Depends(current_principal)],
        cid: Annotated[str, Depends(correlation_id)],
    ) -> DecisionResponse:
        return await service.decide(principal, claim_id, cid)

    return app
