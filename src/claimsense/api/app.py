"""HTTP API for the co-pilot.

Every route except /healthz requires a verified user bearer token (tested in
tests/test_api.py::test_every_data_route_requires_auth). Authorisation (RBAC + record
entitlement, security/rbac.py) runs in code before any claim data is loaded or any agent
is built. Errors use the ErrorResponse contract, which never carries claim data.

    GET  /claims                           LIST_CLAIMS       adjuster, supervisor
    POST /claims/{id}/decision             GET_DECISION      adjuster (own), supervisor (region)
    POST /claims/{id}/adjuster-decision    CONFIRM_DECISION  assigned adjuster only
    GET  /audit                            READ_AUDIT        supervisor, auditor
"""

import contextlib
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from claimsense.agents.runner import AgentsSdkProvider
from claimsense.config import Settings
from claimsense.contracts.cms import AdjusterDecisionRecord, AdjusterDecisionWrite, ClaimList, ClaimSummary
from claimsense.contracts.common import ErrorResponse, Outcome
from claimsense.contracts.decision import AuditRecord, DecisionResponse
from claimsense.data.audit import InMemoryAuditLog
from claimsense.data.drafts import IdempotencyConflict, InvalidIdempotencyKey, StateConflict
from claimsense.data.http_repository import DataAccessUnavailable, HttpRepositoryProvider
from claimsense.data.repository import RepositoryProvider, load_local_repository
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.observability.metrics import Metrics, MetricsMiddleware, metrics_endpoint
from claimsense.pipeline import DecisionService
from claimsense.retrieval import load_clause_corpus
from claimsense.security.rbac import Action
from claimsense.security.tokens import AuthenticationError, principal_from_user_token, unverified_subject

logger = logging.getLogger("claimsense.api")
_bearer = HTTPBearer(auto_error=False)
_ERRORS = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}}


class AdjusterDecisionRequest(BaseModel):
    """What the adjuster sends. Identity, claim and confirmation ID come from the token, path and header."""

    draft_id: UUID
    action: Literal["CONFIRM", "OVERRIDE"]
    final_outcome: Outcome
    override_reason: str | None = None


def build_repositories(settings: Settings) -> RepositoryProvider:
    """Through the data access boundary when configured (compose, AWS); in-process otherwise."""
    if settings.data_access_url:
        return HttpRepositoryProvider(settings)
    return load_local_repository(settings.data_dir)


def build_default_service(settings: Settings, metrics: Metrics | None = None) -> DecisionService:
    retriever = load_clause_corpus(settings.clause_corpus_path)
    return DecisionService(
        repositories=build_repositories(settings),
        provider=AgentsSdkProvider(settings.model_id, retriever, settings.agent_timeout_s, settings.retrieval_top_k),
        audit=InMemoryAuditLog(settings.audit_log_path, layer="copilot-api"),
        settings=settings,
        metrics=metrics,
    )


def _error(status: int, code: str, message: str, request: Request) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, correlation_id=request.headers.get("x-correlation-id", ""))
    return JSONResponse(status_code=status, content=body.model_dump())


def create_app(
    service: DecisionService | None = None, settings: Settings | None = None, metrics: Metrics | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    metrics = metrics or Metrics("copilot-api")
    service = service or build_default_service(settings, metrics)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        close = getattr(service.repositories, "aclose", None)
        if close:
            await close()

    app = FastAPI(title="ClaimSense AI co-pilot", version="0.5.0", lifespan=lifespan)
    app.state.service, app.state.metrics = service, metrics
    app.add_middleware(MetricsMiddleware, metrics=metrics)

    # ---------------------------------------------------------------- authentication

    def correlation_id(x_correlation_id: Annotated[str | None, Header()] = None) -> str:
        return x_correlation_id or str(uuid4())

    def current_principal(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        cid: Annotated[str, Depends(correlation_id)],
    ) -> Principal:
        token = credentials.credentials if credentials else None
        try:
            if token is None:
                raise AuthenticationError("missing bearer token")
            return principal_from_user_token(token, settings)
        except AuthenticationError as exc:
            claimed = unverified_subject(token)
            service.audit.record(
                user_id="anonymous",
                action="AUTHENTICATE",
                resource=f"{request.method} {request.url.path}",
                result="DENIED",
                reason=f"authentication failed: {exc}" + (f" (unverified sub={claimed})" if claimed else ""),
                correlation_id=cid,
            )
            raise

    PrincipalDep = Annotated[Principal, Depends(current_principal)]
    CorrelationDep = Annotated[str, Depends(correlation_id)]

    # ---------------------------------------------------------------- error mapping

    @app.exception_handler(AuthenticationError)
    async def _401(request: Request, exc: AuthenticationError) -> JSONResponse:
        return _error(401, "UNAUTHENTICATED", "valid bearer token required", request)

    @app.exception_handler(AccessDenied)
    async def _403(request: Request, exc: AccessDenied) -> JSONResponse:
        return _error(403, "FORBIDDEN", "not entitled to this resource", request)

    @app.exception_handler(IdempotencyConflict)
    async def _409i(request: Request, exc: IdempotencyConflict) -> JSONResponse:
        return _error(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with a different body", request)

    @app.exception_handler(StateConflict)
    async def _409s(request: Request, exc: StateConflict) -> JSONResponse:
        return _error(409, "STATE_CONFLICT", str(exc)[:300], request)

    @app.exception_handler(InvalidIdempotencyKey)
    async def _400(request: Request, exc: InvalidIdempotencyKey) -> JSONResponse:
        return _error(400, "VALIDATION_ERROR", str(exc)[:300], request)

    @app.exception_handler(DataAccessUnavailable)
    async def _503(request: Request, exc: DataAccessUnavailable) -> JSONResponse:
        logger.error("data access boundary unavailable: %s", exc)
        return _error(503, "UPSTREAM_UNAVAILABLE", "claims data is temporarily unavailable", request)

    # ---------------------------------------------------------------- routes

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}  # liveness only: no data, no auth

    # Prometheus scrape endpoint, protected by the metrics scrape token (ADR-026).
    app.add_api_route(
        "/metrics",
        metrics_endpoint(metrics, settings.metrics_token, service.audit, "copilot-api"),
        methods=["GET"],
        include_in_schema=False,
    )

    @app.get("/claims", response_model=ClaimList, responses=_ERRORS)
    async def list_claims(principal: PrincipalDep, cid: CorrelationDep) -> ClaimList:
        claims = await service.list_claims(principal, cid)
        return ClaimList(
            items=[
                ClaimSummary(
                    claim_id=c.claim_id, status=c.status, loss_type=c.loss_type, assigned_adjuster=c.assigned_adjuster
                )
                for c in claims
            ]
        )

    @app.post("/claims/{claim_id}/decision", response_model=DecisionResponse, responses=_ERRORS)
    async def decide(claim_id: str, principal: PrincipalDep, cid: CorrelationDep) -> DecisionResponse:
        return await service.decide(principal, claim_id, cid)

    @app.post("/claims/{claim_id}/adjuster-decision", response_model=AdjusterDecisionRecord, responses=_ERRORS)
    async def adjuster_decision(
        claim_id: str,
        body: AdjusterDecisionRequest,
        principal: PrincipalDep,
        cid: CorrelationDep,
        idempotency_key: Annotated[UUID, Header(description="A new UUID per confirmation; reuse it to retry")],
    ) -> AdjusterDecisionRecord:
        write = AdjusterDecisionWrite(
            confirmation_id=idempotency_key,
            claim_id=claim_id,
            draft_id=body.draft_id,
            adjuster_id=principal.user_id,  # from the verified token, never from the body
            action=body.action,
            final_outcome=body.final_outcome,
            override_reason=body.override_reason,
            decided_at=datetime.now(UTC),
        )
        return await service.confirm(principal, write, cid)

    @app.get("/audit", response_model=list[AuditRecord], responses=_ERRORS)
    async def read_audit(
        principal: PrincipalDep,
        cid: CorrelationDep,
        correlation_id_filter: Annotated[str | None, Query(alias="correlation_id")] = None,
        resource: str | None = None,
        user_id: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> list[AuditRecord]:
        service.authorize(principal, Action.READ_AUDIT, "audit", cid)
        records = [
            r
            for r in service.audit.records()
            if (correlation_id_filter is None or r.correlation_id == correlation_id_filter)
            and (resource is None or r.resource == resource)
            and (user_id is None or r.user_id == user_id)
        ]
        return records[-limit:]

    return app
