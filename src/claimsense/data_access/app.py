"""Data access service: REST interface to the client systems, plus the MCP server at /mcp.

REST routes are for service-to-service calls from the co-pilot API. Each request must carry:
    Authorization: Bearer <service token>   (verified: role SERVICE, audience data-access)
    X-User-Token:  <user token>             (verified: the human the call is made for)
Every route except /healthz requires both (tested in tests/test_data_access.py).
"""

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse

from claimsense.config import Settings
from claimsense.contracts.cms import (
    AdjusterDecisionRecord,
    AdjusterDecisionWrite,
    Claim,
    ClaimRecordList,
    DraftDecisionRecord,
    DraftDecisionWrite,
)
from claimsense.contracts.common import ErrorResponse
from claimsense.contracts.dms import Document, DocumentBundle
from claimsense.contracts.pas import Policy
from claimsense.data.audit import AuditLog, InMemoryAuditLog
from claimsense.data.drafts import IdempotencyConflict, InvalidIdempotencyKey, StateConflict
from claimsense.data.store import SyntheticStore, load_synthetic_store
from claimsense.data_access.gate import Caller, Gate
from claimsense.data_access.mcp_server import AuditRefusedMcpRequests, build_mcp_server
from claimsense.domain.entitlement import AccessDenied, is_entitled
from claimsense.observability.metrics import Metrics, MetricsMiddleware, metrics_endpoint
from claimsense.security.rbac import Action, visible_claims
from claimsense.security.tokens import (
    AuthenticationError,
    principal_from_user_token,
    unverified_subject,
    verify_service_token,
)

logger = logging.getLogger("claimsense.data_access")


def _error(status: int, code: str, message: str, correlation_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=ErrorResponse(code=code, message=message, correlation_id=correlation_id).model_dump(),
    )


def create_data_access_app(
    store: SyntheticStore | None = None,
    audit: AuditLog | None = None,
    settings: Settings | None = None,
    metrics: Metrics | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    metrics = metrics or Metrics("data-access")
    store = store or load_synthetic_store(settings.data_dir)
    audit = audit or InMemoryAuditLog(settings.audit_log_path, layer="data-access")
    gate = Gate(audit)
    mcp = build_mcp_server(store, gate, settings)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="ClaimSense data access boundary", version="0.5.0", lifespan=lifespan)
    app.state.store, app.state.audit, app.state.metrics = store, audit, metrics
    app.add_middleware(MetricsMiddleware, metrics=metrics)

    # ---------------------------------------------------------------- authentication

    def correlation_id(x_correlation_id: Annotated[str | None, Header()] = None) -> str:
        return x_correlation_id or f"da-{uuid4()}"

    def authenticated_caller(
        request: Request,
        cid: Annotated[str, Depends(correlation_id)],
        authorization: Annotated[str | None, Header()] = None,
        x_user_token: Annotated[str | None, Header()] = None,
    ) -> Caller:
        service: str | None = None
        try:
            if not authorization or not authorization.lower().startswith("bearer "):
                raise AuthenticationError("missing service bearer token")
            service = verify_service_token(authorization[7:], settings)
            if not x_user_token:
                raise AuthenticationError("missing X-User-Token (on-behalf-of user)")
            principal = principal_from_user_token(x_user_token, settings)
        except AuthenticationError as exc:
            claimed = unverified_subject(x_user_token)
            audit.record(
                user_id="anonymous",
                caller=service,
                action="AUTHENTICATE",
                resource=f"{request.method} {request.url.path}",
                result="DENIED",
                reason=f"authentication failed: {exc}" + (f" (unverified sub={claimed})" if claimed else ""),
                correlation_id=cid,
                layer="data-access",
            )
            raise
        return Caller(principal=principal, service=service, correlation_id=cid, layer="data-access")

    CallerDep = Annotated[Caller, Depends(authenticated_caller)]

    # ---------------------------------------------------------------- error mapping

    @app.exception_handler(AuthenticationError)
    async def _401(request: Request, exc: AuthenticationError) -> JSONResponse:
        return _error(
            401,
            "UNAUTHENTICATED",
            "valid service and user tokens required",
            request.headers.get("x-correlation-id", ""),
        )

    @app.exception_handler(AccessDenied)
    async def _403(request: Request, exc: AccessDenied) -> JSONResponse:
        return _error(403, "FORBIDDEN", "not entitled to this resource", request.headers.get("x-correlation-id", ""))

    @app.exception_handler(IdempotencyConflict)
    async def _409i(request: Request, exc: IdempotencyConflict) -> JSONResponse:
        return _error(
            409,
            "IDEMPOTENCY_CONFLICT",
            "Idempotency-Key reused with a different body",
            request.headers.get("x-correlation-id", ""),
        )

    @app.exception_handler(StateConflict)
    async def _409s(request: Request, exc: StateConflict) -> JSONResponse:
        return _error(409, "STATE_CONFLICT", str(exc)[:300], request.headers.get("x-correlation-id", ""))

    @app.exception_handler(InvalidIdempotencyKey)
    async def _400(request: Request, exc: InvalidIdempotencyKey) -> JSONResponse:
        return _error(400, "VALIDATION_ERROR", str(exc)[:300], request.headers.get("x-correlation-id", ""))

    # ---------------------------------------------------------------- routes

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}  # liveness only: no data, no auth

    app.add_api_route(  # Prometheus scrape endpoint, protected by the metrics scrape token (ADR-026)
        "/metrics",
        metrics_endpoint(metrics, settings.metrics_token, audit, "data-access"),
        methods=["GET"],
        include_in_schema=False,
    )

    @app.get("/cms/claims", response_model=ClaimRecordList)
    def list_claims(caller: CallerDep) -> ClaimRecordList:
        gate.allow(caller, Action.LIST_CLAIMS, "claims")
        return ClaimRecordList(items=visible_claims(caller.principal, store.list_claims()))

    @app.get("/cms/claims/{claim_id}", response_model=Claim)
    def get_claim(claim_id: str, caller: CallerDep) -> Claim:
        claim = store.get_claim(claim_id)
        gate.allow(caller, Action.READ_CLAIM, claim_id, claim)
        return claim  # type: ignore[return-value]  (allow() refuses a missing claim)

    @app.get("/pas/policies/{policy_id}", response_model=Policy)
    def get_policy(policy_id: str, caller: CallerDep) -> Policy:
        # A policy is readable through any claim on it that the user is entitled to.
        claim = next((c for c in store.claims_for_policy(policy_id) if is_entitled(caller.principal, c)), None)
        gate.allow(caller, Action.READ_POLICY, policy_id, claim)
        return store.get_policy(policy_id)  # type: ignore[return-value]

    @app.get("/dms/claims/{claim_id}/documents", response_model=DocumentBundle)
    def get_claim_documents(claim_id: str, caller: CallerDep) -> DocumentBundle:
        gate.allow(caller, Action.READ_DOCUMENTS, claim_id, store.get_claim(claim_id))
        return DocumentBundle(claim_id=claim_id, items=store.documents_for_claim(claim_id))

    @app.get("/dms/documents/{doc_id}", response_model=Document)
    def get_document(doc_id: str, caller: CallerDep) -> Document:
        # Knowing a document ID is not enough: the document's claim must be one the user may read.
        doc = store.get_document(doc_id)
        gate.allow(caller, Action.READ_DOCUMENTS, doc_id, store.get_claim(doc.claim_id) if doc else None)
        return doc  # type: ignore[return-value]

    @app.put("/cms/claims/{claim_id}/draft-decision", response_model=DraftDecisionRecord)
    def put_draft(
        claim_id: str,
        body: DraftDecisionWrite,
        caller: CallerDep,
        idempotency_key: Annotated[str, Header()],
    ) -> DraftDecisionRecord:
        gate.allow(caller, Action.WRITE_DRAFT, claim_id, store.get_claim(claim_id))
        if body.claim_id != claim_id:
            raise InvalidIdempotencyKey("body claim_id does not match the path")
        return store.put_draft(idempotency_key, body)

    @app.post("/cms/claims/{claim_id}/adjuster-decision", response_model=AdjusterDecisionRecord)
    def record_adjuster_decision(
        claim_id: str,
        body: AdjusterDecisionWrite,
        caller: CallerDep,
        idempotency_key: Annotated[str, Header()],
    ) -> AdjusterDecisionRecord:
        if body.adjuster_id != caller.principal.user_id:  # rule A4: identity comes from the token
            raise gate.denied(caller, Action.CONFIRM_DECISION, claim_id, "adjuster_id does not match the token")
        gate.allow(caller, Action.CONFIRM_DECISION, claim_id, store.get_claim(claim_id))
        if body.claim_id != claim_id:
            raise InvalidIdempotencyKey("body claim_id does not match the path")
        return store.record_adjuster_decision(idempotency_key, body)

    # MCP server for interactive clients; refusals before tools run are audited by the wrapper.
    app.mount("/", AuditRefusedMcpRequests(mcp_app, audit, settings))
    return app
