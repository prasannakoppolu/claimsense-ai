"""Shared types for every ClaimSense contract.

Conventions
- All models forbid unknown fields, so a contract change is a deliberate code change.
- Money is Decimal with 2 decimal places, in USD, never float.
- Datetimes are local wall-clock times in the policy's jurisdiction, named by
  ``Policy.timezone`` (IANA). All date comparisons happen in code, in that zone (ADR-001).
- Every record carries ``synthetic: true``. No production or personal data is ever accepted.
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]

ClaimId = Annotated[str, StringConstraints(pattern=r"^CLM-\d{4}$")]
PolicyId = Annotated[str, StringConstraints(pattern=r"^POL-\d{5}$")]
DocId = Annotated[str, StringConstraints(pattern=r"^DOC-[A-Z0-9-]+$")]
UserId = Annotated[str, StringConstraints(pattern=r"^(ADJ|SUP|AUD)-\d{3}$")]
ClauseId = Annotated[str, StringConstraints(pattern=r"^(PM-\d+\.\d+|END-[A-Z]+)$")]
WordingVersion = Annotated[str, StringConstraints(pattern=r"^PM-\d{4}\.\d+$")]

Outcome = Literal["APPROVE", "DENY", "REFER_SIU", "ESCALATE"]
CoverSection = Literal["collision", "comprehensive"]
Region = Literal["CENTRAL", "NORTH", "SOUTH"]


class ErrorResponse(Contract):
    """Error body returned by every client-system adapter and by the co-pilot API.

    It never carries claim, policy or document fields, so a refusal leaks nothing.
    """

    code: Literal[
        "UNAUTHENTICATED",
        "FORBIDDEN",
        "NOT_FOUND",
        "VALIDATION_ERROR",
        "IDEMPOTENCY_CONFLICT",
        "STATE_CONFLICT",
        "UPSTREAM_TIMEOUT",
        "UPSTREAM_UNAVAILABLE",
        "INTERNAL",
    ]
    message: Annotated[str, StringConstraints(max_length=300)]
    correlation_id: str
