"""Draft-decision store implementing the CMS write contract's idempotency rules.

Rules (docs/milestone-2/05-system-contracts.md):
  D1  Idempotency-Key must equal str(run_id)
  D3  same key + same body  -> stored record returned with replayed=True
  D4  same key + other body -> IdempotencyConflict
  D5  new key, same claim   -> new version; previous draft SUPERSEDED
  D6  claim already CONFIRMED/CLOSED -> StateConflict
  D7  status is only ever DRAFT_PENDING_ADJUSTER (or SUPERSEDED for older versions)
  D8  writes are serialised (lock)
"""

from __future__ import annotations

import hashlib
import json
import threading
from uuid import uuid4

from claimsense.contracts.cms import DraftDecisionRecord, DraftDecisionWrite


class IdempotencyConflict(Exception):
    """Same Idempotency-Key reused with a different body."""


class StateConflict(Exception):
    """The claim no longer accepts drafts (already confirmed or closed)."""


class InvalidIdempotencyKey(ValueError):
    """Idempotency-Key missing or not equal to the run_id."""


def body_sha256(write: DraftDecisionWrite) -> str:
    canonical = json.dumps(write.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class DraftStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_key: dict[str, tuple[str, DraftDecisionRecord]] = {}
        self._history: dict[str, list[DraftDecisionRecord]] = {}
        self._closed_claims: set[str] = set()

    def mark_confirmed(self, claim_id: str) -> None:
        """Called when an adjuster confirms. After this, drafts are refused (D6)."""
        with self._lock:
            self._closed_claims.add(claim_id)

    def put(self, idempotency_key: str, write: DraftDecisionWrite) -> DraftDecisionRecord:
        if idempotency_key != str(write.run_id):
            raise InvalidIdempotencyKey("Idempotency-Key must equal run_id")
        digest = body_sha256(write)

        with self._lock:
            if idempotency_key in self._by_key:
                stored_digest, record = self._by_key[idempotency_key]
                if stored_digest != digest:
                    raise IdempotencyConflict(idempotency_key)
                return record.model_copy(update={"replayed": True})

            if write.claim_id in self._closed_claims:
                raise StateConflict(f"{write.claim_id} is confirmed or closed")

            history = self._history.setdefault(write.claim_id, [])
            if history:
                history[-1] = history[-1].model_copy(update={"status": "SUPERSEDED"})

            record = DraftDecisionRecord(
                draft_id=uuid4(),
                claim_id=write.claim_id,
                run_id=write.run_id,
                version=len(history) + 1,
                status="DRAFT_PENDING_ADJUSTER",
                body_sha256=digest,
                replayed=False,
            )
            history.append(record)
            self._by_key[idempotency_key] = (digest, record)
            return record

    def history(self, claim_id: str) -> list[DraftDecisionRecord]:
        with self._lock:
            return list(self._history.get(claim_id, []))
