"""ClaimsRepository over HTTP to the data access boundary (ADR-022).

Every request carries two credentials:

    Authorization: Bearer <service token>    proves the caller is the co-pilot API
    X-User-Token:  <user token>              the human the call is made on behalf of
    X-Correlation-Id: <id>                   joins this call to the co-pilot's audit record

The boundary verifies both, re-checks the user's entitlement and writes its own audit
record. A forged or missing user token is refused there even if the service token is valid.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from pydantic import BaseModel

from claimsense.config import Settings
from claimsense.contracts.cms import (
    AdjusterDecisionRecord,
    AdjusterDecisionWrite,
    Claim,
    ClaimRecordList,
    DraftDecisionRecord,
    DraftDecisionWrite,
)
from claimsense.contracts.dms import Document, DocumentBundle
from claimsense.contracts.pas import Policy
from claimsense.data.drafts import IdempotencyConflict, InvalidIdempotencyKey, StateConflict
from claimsense.domain.entitlement import AccessDenied, Principal
from claimsense.security.tokens import mint_service_token

_RETRY_DELAYS_S = (0.25, 0.5)  # docs/milestone-2/05-system-contracts.md §5


class DataAccessUnavailable(Exception):
    """The boundary could not be reached or failed (timeout, 5xx). Never treated as 'no data'."""


class HttpClaimsRepository:
    def __init__(self, client: httpx.AsyncClient, settings: Settings, user_token: str, correlation_id: str) -> None:
        self._client = client
        self._settings = settings
        self._user_token = user_token
        self._correlation_id = correlation_id

    # ----------------------------------------------------------------- reads

    async def get_claim(self, claim_id: str) -> Claim | None:
        resp = await self._send("GET", f"/cms/claims/{claim_id}")
        if resp.status_code in (403, 404):  # forbidden and unknown look the same
            return None
        return Claim.model_validate(self._ok(resp))

    async def list_claims(self) -> list[Claim]:
        return ClaimRecordList.model_validate(self._ok(await self._send("GET", "/cms/claims"))).items

    async def get_policy(self, policy_id: str) -> Policy | None:
        resp = await self._send("GET", f"/pas/policies/{policy_id}")
        if resp.status_code == 404:
            return None
        return Policy.model_validate(self._ok(resp))

    async def documents_for_claim(self, claim_id: str) -> list[Document]:
        resp = await self._send("GET", f"/dms/claims/{claim_id}/documents")
        return DocumentBundle.model_validate(self._ok(resp)).items

    # ---------------------------------------------------------------- writes

    async def put_draft(self, idempotency_key: str, write: DraftDecisionWrite) -> DraftDecisionRecord:
        resp = await self._send("PUT", f"/cms/claims/{write.claim_id}/draft-decision", write, idempotency_key)
        return DraftDecisionRecord.model_validate(self._ok(resp))

    async def record_adjuster_decision(
        self, idempotency_key: str, write: AdjusterDecisionWrite
    ) -> AdjusterDecisionRecord:
        resp = await self._send("POST", f"/cms/claims/{write.claim_id}/adjuster-decision", write, idempotency_key)
        return AdjusterDecisionRecord.model_validate(self._ok(resp))

    # --------------------------------------------------------------- helpers

    async def _send(
        self, method: str, path: str, body: BaseModel | None = None, idempotency_key: str | None = None
    ) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {mint_service_token(self._settings)}",
            "X-User-Token": self._user_token,
            "X-Correlation-Id": self._correlation_id,
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        content = body.model_dump_json() if body is not None else None
        if content:
            headers["Content-Type"] = "application/json"

        # GETs are safe to retry; writes are safe because they carry an Idempotency-Key (rule D9).
        for delay in (*_RETRY_DELAYS_S, None):
            try:
                resp = await self._client.request(method, path, headers=headers, content=content)
                if resp.status_code < 500 or delay is None:
                    return resp
            except httpx.TransportError as exc:
                if delay is None:
                    raise DataAccessUnavailable(f"{method} {path}: {type(exc).__name__}") from exc
            await asyncio.sleep(delay)
        raise DataAccessUnavailable(f"{method} {path}: retries exhausted")  # pragma: no cover

    @staticmethod
    def _ok(resp: httpx.Response) -> Any:
        if resp.status_code < 300:
            return resp.json()
        code = _error_code(resp)
        if resp.status_code == 403:
            raise AccessDenied("refused by the data access boundary")
        if resp.status_code == 409:
            raise IdempotencyConflict(code) if code == "IDEMPOTENCY_CONFLICT" else StateConflict(code)
        if resp.status_code == 400:
            raise InvalidIdempotencyKey(code)
        raise DataAccessUnavailable(f"data access boundary returned {resp.status_code} {code}")


def _error_code(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("code", ""))
    except ValueError:
        return ""


class HttpRepositoryProvider:
    """One shared connection pool; a repository bound to each request's principal."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        if not settings.data_access_url and client is None:
            raise ValueError("data_access_url is not configured")
        self._settings = settings
        self._client = client or httpx.AsyncClient(
            base_url=settings.data_access_url or "", timeout=settings.data_access_timeout_s
        )

    def for_principal(self, principal: Principal, correlation_id: str) -> HttpClaimsRepository:
        return HttpClaimsRepository(self._client, self._settings, principal.token, correlation_id)

    async def aclose(self) -> None:
        await self._client.aclose()
