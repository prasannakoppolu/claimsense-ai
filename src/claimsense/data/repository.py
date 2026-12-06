"""Read access to the three client systems (CMS, PAS, DMS)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from claimsense.contracts.cms import Claim
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy


class ClaimsRepository(Protocol):
    def get_claim(self, claim_id: str) -> Claim | None: ...
    def list_claims(self) -> list[Claim]: ...
    def get_policy(self, policy_id: str) -> Policy | None: ...
    def documents_for_claim(self, claim_id: str) -> list[Document]: ...


class InMemoryRepository:
    """Validated, read-only view over synthetic records."""

    def __init__(self, claims: Iterable[Claim], policies: Iterable[Policy], documents: Iterable[Document]) -> None:
        self._claims = {c.claim_id: c for c in claims}
        self._policies = {p.policy_id: p for p in policies}
        self._documents: dict[str, list[Document]] = {}
        for doc in documents:
            self._documents.setdefault(doc.claim_id, []).append(doc)

    def get_claim(self, claim_id: str) -> Claim | None:
        return self._claims.get(claim_id)

    def list_claims(self) -> list[Claim]:
        return sorted(self._claims.values(), key=lambda c: c.claim_id)

    def get_policy(self, policy_id: str) -> Policy | None:
        return self._policies.get(policy_id)

    def documents_for_claim(self, claim_id: str) -> list[Document]:
        return list(self._documents.get(claim_id, []))


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_synthetic_repository(data_dir: Path) -> InMemoryRepository:
    """Load the generated synthetic dataset (see data/synthetic/README.md)."""
    return InMemoryRepository(
        claims=[Claim.model_validate(r) for r in _read_jsonl(data_dir / "claims.jsonl")],
        policies=[Policy.model_validate(r) for r in _read_jsonl(data_dir / "policies.jsonl")],
        documents=[Document.model_validate(r) for r in _read_jsonl(data_dir / "documents.jsonl")],
    )
