"""How the co-pilot reaches the client systems.

`ClaimsRepository` is the interface the pipeline uses. It is always obtained FOR a
principal (`RepositoryProvider.for_principal`), so that when it is backed by the data
access boundary every call carries the user's identity and is checked and audited there.

    LocalRepository          in-process, over SyntheticStore (tests, evaluation, local dev)
    HttpClaimsRepository     over HTTP to the data access service (data/http_repository.py)
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from claimsense.contracts.cms import (
    AdjusterDecisionRecord,
    AdjusterDecisionWrite,
    Claim,
    DraftDecisionRecord,
    DraftDecisionWrite,
)
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy
from claimsense.data.store import SyntheticStore, load_synthetic_store
from claimsense.domain.entitlement import Principal


class ClaimsRepository(Protocol):
    async def get_claim(self, claim_id: str) -> Claim | None: ...
    async def list_claims(self) -> list[Claim]: ...
    async def get_policy(self, policy_id: str) -> Policy | None: ...
    async def documents_for_claim(self, claim_id: str) -> list[Document]: ...
    async def put_draft(self, idempotency_key: str, write: DraftDecisionWrite) -> DraftDecisionRecord: ...
    async def record_adjuster_decision(
        self, idempotency_key: str, write: AdjusterDecisionWrite
    ) -> AdjusterDecisionRecord: ...


class RepositoryProvider(Protocol):
    def for_principal(self, principal: Principal, correlation_id: str) -> ClaimsRepository: ...


class LocalRepository:
    """In-process repository over a SyntheticStore. Access control is applied by the caller."""

    def __init__(self, store: SyntheticStore) -> None:
        self.store = store

    def for_principal(self, principal: Principal, correlation_id: str) -> LocalRepository:
        return self

    async def get_claim(self, claim_id: str) -> Claim | None:
        return self.store.get_claim(claim_id)

    async def list_claims(self) -> list[Claim]:
        return self.store.list_claims()

    async def get_policy(self, policy_id: str) -> Policy | None:
        return self.store.get_policy(policy_id)

    async def documents_for_claim(self, claim_id: str) -> list[Document]:
        return self.store.documents_for_claim(claim_id)

    async def put_draft(self, idempotency_key: str, write: DraftDecisionWrite) -> DraftDecisionRecord:
        return self.store.put_draft(idempotency_key, write)

    async def record_adjuster_decision(
        self, idempotency_key: str, write: AdjusterDecisionWrite
    ) -> AdjusterDecisionRecord:
        return self.store.record_adjuster_decision(idempotency_key, write)


def load_local_repository(data_dir: Path) -> LocalRepository:
    return LocalRepository(load_synthetic_store(data_dir))
