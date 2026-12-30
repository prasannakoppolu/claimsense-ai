"""SyntheticStore: the in-memory stand-in for the client's CMS, PAS and DMS.

It holds records and implements the write contracts (draft decisions, adjuster
decisions) with their idempotency rules. It knows nothing about users: access control
is applied by whoever exposes it (the data access service, or LocalRepository in tests).
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable
from pathlib import Path

from claimsense.contracts.cms import (
    AdjusterDecisionRecord,
    AdjusterDecisionWrite,
    Claim,
    DraftDecisionRecord,
    DraftDecisionWrite,
)
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy
from claimsense.data.drafts import DraftStore, IdempotencyConflict, InvalidIdempotencyKey, StateConflict


class SyntheticStore:
    def __init__(self, claims: Iterable[Claim], policies: Iterable[Policy], documents: Iterable[Document]) -> None:
        self._claims = {c.claim_id: c for c in claims}
        self._policies = {p.policy_id: p for p in policies}
        self._documents: dict[str, list[Document]] = {}
        self._documents_by_id: dict[str, Document] = {}
        for doc in documents:
            self._documents.setdefault(doc.claim_id, []).append(doc)
            self._documents_by_id[doc.doc_id] = doc
        self.drafts = DraftStore()
        self._confirmations: dict[str, tuple[str, AdjusterDecisionRecord]] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- reads

    def get_claim(self, claim_id: str) -> Claim | None:
        return self._claims.get(claim_id)

    def list_claims(self) -> list[Claim]:
        return sorted(self._claims.values(), key=lambda c: c.claim_id)

    def get_policy(self, policy_id: str) -> Policy | None:
        return self._policies.get(policy_id)

    def claims_for_policy(self, policy_id: str) -> list[Claim]:
        return [c for c in self._claims.values() if c.policy_id == policy_id]

    def documents_for_claim(self, claim_id: str) -> list[Document]:
        return list(self._documents.get(claim_id, []))

    def get_document(self, doc_id: str) -> Document | None:
        return self._documents_by_id.get(doc_id)

    # --------------------------------------------------------------- writes

    def put_draft(self, idempotency_key: str, write: DraftDecisionWrite) -> DraftDecisionRecord:
        return self.drafts.put(idempotency_key, write)

    def record_adjuster_decision(self, idempotency_key: str, write: AdjusterDecisionWrite) -> AdjusterDecisionRecord:
        """Rules A1-A3 (docs/milestone-2/05-system-contracts.md)."""
        if idempotency_key != str(write.confirmation_id):
            raise InvalidIdempotencyKey("Idempotency-Key must equal confirmation_id")
        # Compare what the adjuster decided, not when the server stamped it, so an honest
        # retry with the same key is a replay rather than a conflict.
        intent = write.model_dump(mode="json", exclude={"decided_at"})
        digest = hashlib.sha256(json.dumps(intent, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with self._lock:
            if idempotency_key in self._confirmations:  # A1
                stored_digest, record = self._confirmations[idempotency_key]
                if stored_digest != digest:
                    raise IdempotencyConflict(idempotency_key)
                return record.model_copy(update={"replayed": True})
            if any(r.claim_id == write.claim_id for _, r in self._confirmations.values()):  # A3
                raise StateConflict(f"{write.claim_id} is already confirmed")
            history = self.drafts.history(write.claim_id)
            if not history or history[-1].draft_id != write.draft_id:  # A2
                raise StateConflict("draft_id is not the latest draft for this claim")
            record = AdjusterDecisionRecord(
                confirmation_id=write.confirmation_id,
                claim_id=write.claim_id,
                status="CONFIRMED",
                final_outcome=write.final_outcome,
                replayed=False,
            )
            self._confirmations[idempotency_key] = (digest, record)
            self.drafts.mark_confirmed(write.claim_id)
            return record


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_synthetic_store(data_dir: Path) -> SyntheticStore:
    """Load a dataset folder: the generated JSONL files (data/synthetic) or the client's CSV
    exports (data/client_sample, ADR-031), whichever the folder holds."""
    from claimsense.data.client_csv import is_client_dataset, read_client_dataset

    if is_client_dataset(data_dir):
        claims, policies, documents = read_client_dataset(data_dir)
        return SyntheticStore(claims=claims, policies=policies, documents=documents)
    return SyntheticStore(
        claims=[Claim.model_validate(r) for r in _read_jsonl(data_dir / "claims.jsonl")],
        policies=[Policy.model_validate(r) for r in _read_jsonl(data_dir / "policies.jsonl")],
        documents=[Document.model_validate(r) for r in _read_jsonl(data_dir / "documents.jsonl")],
    )
