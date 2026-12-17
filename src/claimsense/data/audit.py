"""Append-only, hash-chained audit trail: one record per call, granted or denied (ADR-024).

Each service keeps its own log (`layer`). A request carries one correlation ID across
layers, so a single access attempt can be followed from the co-pilot API into the
data access boundary. Every record stores the hash of the previous record, so an edited,
inserted or deleted record breaks the chain; `verify_chain` (and scripts/verify_audit.py)
checks it independently of the services that wrote it.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID, uuid4

from claimsense.contracts.decision import AuditRecord

Layer = Literal["copilot-api", "data-access", "mcp"]
GENESIS = "0" * 64


def _hash_of(record: AuditRecord) -> str:
    """SHA-256 over the record's canonical JSON, excluding its own hash."""
    fields = record.model_dump(mode="json", exclude={"record_hash"})
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditLog(Protocol):
    def record(
        self,
        *,
        user_id: str,
        action: str,
        resource: str,
        result: str,
        correlation_id: str,
        reason: str | None = None,
        run_id: UUID | None = None,
        caller: str | None = None,
        layer: Layer | None = None,
    ) -> AuditRecord: ...

    def records(self) -> list[AuditRecord]: ...


class InMemoryAuditLog:
    """Thread-safe, hash-chained audit log, optionally mirrored to an append-only JSONL file."""

    def __init__(self, path: Path | None = None, layer: Layer = "copilot-api") -> None:
        self._records: list[AuditRecord] = []
        self._lock = threading.Lock()
        self._path = path
        self._layer: Layer = layer
        self._last_hash = GENESIS
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():  # continue an existing chain after a restart
                existing = read_jsonl(path)
                if existing:
                    self._last_hash = existing[-1].record_hash

    def record(
        self,
        *,
        user_id: str,
        action: str,
        resource: str,
        result: str,
        correlation_id: str,
        reason: str | None = None,
        run_id: UUID | None = None,
        caller: str | None = None,
        layer: Layer | None = None,
    ) -> AuditRecord:
        with self._lock:
            draft = AuditRecord(
                audit_id=uuid4(),
                ts=datetime.now(UTC),
                layer=layer or self._layer,
                user_id=user_id,
                caller=caller,
                action=action,
                resource=resource,
                result=result,
                reason=reason,
                correlation_id=correlation_id,
                run_id=run_id,
                prev_hash=self._last_hash,
                record_hash="",
            )
            entry = draft.model_copy(update={"record_hash": _hash_of(draft)})
            self._records.append(entry)
            self._last_hash = entry.record_hash
            if self._path:
                with self._path.open("a") as f:
                    f.write(entry.model_dump_json() + "\n")
            return entry

    def records(self) -> list[AuditRecord]:
        with self._lock:
            return list(self._records)


def read_jsonl(path: Path) -> list[AuditRecord]:
    return [AuditRecord.model_validate_json(line) for line in path.read_text().splitlines() if line.strip()]


def verify_chain(records: Iterable[AuditRecord]) -> list[str]:
    """Return a list of problems; empty means the chain is intact."""
    problems: list[str] = []
    previous = GENESIS
    for i, rec in enumerate(records):
        if rec.prev_hash != previous:
            problems.append(f"record {i} ({rec.audit_id}): prev_hash does not match the previous record")
        if _hash_of(rec) != rec.record_hash:
            problems.append(f"record {i} ({rec.audit_id}): contents were changed after writing")
        previous = rec.record_hash
    return problems
