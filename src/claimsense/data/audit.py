"""Append-only audit trail: one record per call, granted or denied."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from claimsense.contracts.decision import AuditRecord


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
    ) -> AuditRecord: ...

    def records(self) -> list[AuditRecord]: ...


class InMemoryAuditLog:
    """Thread-safe audit log, optionally mirrored to a JSONL file."""

    def __init__(self, path: Path | None = None) -> None:
        self._records: list[AuditRecord] = []
        self._lock = threading.Lock()
        self._path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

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
    ) -> AuditRecord:
        entry = AuditRecord(
            audit_id=uuid4(),
            ts=datetime.now(UTC),
            user_id=user_id,
            action=action,
            resource=resource,
            result=result,
            reason=reason,
            correlation_id=correlation_id,
            run_id=run_id,
        )
        with self._lock:
            self._records.append(entry)
            if self._path:
                with self._path.open("a") as f:
                    f.write(entry.model_dump_json() + "\n")
        return entry

    def records(self) -> list[AuditRecord]:
        with self._lock:
            return list(self._records)
