"""Shared types for every ClaimSense contract.

Conventions
- All models forbid unknown fields, so a contract change is a deliberate code change.
- Money is Decimal with 2 decimal places, in USD, never float.
- Datetimes are local wall-clock times in the policy's jurisdiction, named by
  ``Policy.timezone`` (IANA). All date comparisons happen in code, in that zone (ADR-001).
- Every record carries ``synthetic: true``. No production or personal data is ever accepted.
- Identifiers accept two formats (ADR-031): the generated dataset's (CLM-3001, POL-60001,
  ADJ-101) and the client sample's native ones (CLM-2024-1800, POL-TXA-88000, alice).
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]

CLAIM_ID_PATTERN = r"CLM-\d{4}(?:-\d{4})?"  # CLM-3001 or CLM-2024-1800
ClaimId = Annotated[str, StringConstraints(pattern=rf"^{CLAIM_ID_PATTERN}$")]
PolicyId = Annotated[str, StringConstraints(pattern=r"^POL-(?:\d{5}|[A-Z]{3}-\d{5})$")]  # POL-60001 or POL-TXA-88000
DocId = Annotated[str, StringConstraints(pattern=r"^DOC-[A-Z0-9-]+$")]
# ADJ-101 style IDs, or a directory user name such as "alice" (lower case, 2 to 32 characters).
UserId = Annotated[str, StringConstraints(pattern=r"^(?:(?:ADJ|SUP|AUD)-\d{3}|[a-z][a-z0-9._-]{1,31})$")]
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
