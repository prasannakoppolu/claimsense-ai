"""Document Store (DMS) contracts. Read only.

GET /dms/claims/{claim_id}/documents   -> DocumentList   (metadata only)
GET /dms/documents/{doc_id}            -> Document       (content)

Document text is UNTRUSTED input. It is passed to agents as data inside a delimited
block and never as instructions (ADR-006, risk R-02).
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from .common import ClaimId, Contract, DocId

DocumentType = Literal[
    "FNOL",
    "POLICE_REPORT",
    "REPAIR_ESTIMATE",
    "PHOTOS",
    "WITNESS_STATEMENT",
    "THIRD_PARTY_DETAILS",
    "MEDICAL_NOTE",
    "MECHANIC_REPORT",
    "TOW_RECEIPT",
    "FINANCE_LETTER",
    "WEATHER_REPORT",
    "DRIVER_LICENSE_SUMMARY",
    # The client's document management system's own type names (ADR-031)
    "FNOL_FORM",
    "DAMAGE_PHOTOS",
    "MEDICAL_REPORT",
    "RENTAL_RECEIPT",
]


class DocumentMeta(Contract):
    doc_id: DocId
    claim_id: ClaimId
    type: DocumentType
    received_at: datetime
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: Annotated[int, Field(ge=0, le=5_000_000)]


class DocumentList(Contract):
    claim_id: ClaimId
    items: list[DocumentMeta]


class Document(Contract):
    doc_id: DocId
    claim_id: ClaimId
    type: DocumentType
    text: Annotated[str, StringConstraints(max_length=50_000)]  # OCR/extracted text for photos and scans
    metadata: dict[str, str] | None = None  # e.g. {"taken": "2026-09-03T08:30"} for photos
    trust: Literal["untrusted"] = "untrusted"
    synthetic: Literal[True] = True


class DocumentBundle(Contract):
    """All documents of one claim, with content (data access boundary, GET /dms/claims/{id}/documents)."""

    claim_id: ClaimId
    items: list[Document]
