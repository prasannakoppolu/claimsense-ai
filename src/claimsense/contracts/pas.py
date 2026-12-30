"""Policy Administration System (PAS) contracts. Read only.

GET /pas/policies/{policy_id}                  -> Policy
GET /pas/wordings/{wording_version}/clauses    -> WordingExport   (batch export into the clause corpus)
"""

from typing import Annotated, Literal

from pydantic import Field, NaiveDatetime, StringConstraints, model_validator

from .common import ClauseId, Contract, Money, PolicyId, WordingVersion

Endorsement = Literal["END-PD", "END-BU"]
UseClass = Literal["SOCIAL_DOMESTIC_COMMUTING", "BUSINESS"]


class Vehicle(Contract):
    description: Annotated[str, StringConstraints(max_length=80)]
    # Generated VINs start SYN; the client sample's made-up VINs use the standard 17-character format.
    vin: Annotated[str, StringConstraints(pattern=r"^(?:SYN[A-Z0-9]{14}|[A-HJ-NPR-Z0-9]{17})$")]
    actual_cash_value: Money


class Deductibles(Contract):
    collision: Money | None  # None when the section is not purchased (liability-only policies)
    comprehensive: Money | None


class Policy(Contract):
    policy_id: PolicyId
    wording_version: WordingVersion
    inception: NaiveDatetime  # inclusive, local time in `timezone`
    expiry: NaiveDatetime  # inclusive, local time in `timezone`
    timezone: str = "America/Chicago"
    named_drivers: Annotated[list[str], Field(min_length=1)]
    vehicle: Vehicle
    use_class: UseClass
    deductibles: Deductibles
    endorsements: list[Endorsement]
    status: Literal["ACTIVE", "LAPSED", "CANCELLED"] = "ACTIVE"
    # Sections of cover bought (ADR-031). A liability-only policy has neither: no own-damage cover.
    collision_cover: bool = True
    comprehensive_cover: bool = True
    coverage_type: Annotated[str, StringConstraints(max_length=40)] | None = None  # e.g. "Liability Only"
    liability_limit: Annotated[str, StringConstraints(max_length=40)] | None = None  # e.g. "300000/100000"
    medpay_limit: Money | None = None
    synthetic: Literal[True] = True

    @model_validator(mode="after")
    def period_is_ordered(self):
        if self.expiry <= self.inception:
            raise ValueError("expiry must be after inception")
        return self

    @model_validator(mode="after")
    def deductible_for_each_section_bought(self):
        for section in ("collision", "comprehensive"):
            if getattr(self, f"{section}_cover") and getattr(self.deductibles, section) is None:
                raise ValueError(f"{section} cover is bought but has no deductible")
        return self

    def covers(self, section: str) -> bool:
        return bool(getattr(self, f"{section}_cover"))


class Clause(Contract):
    clause_id: ClauseId
    title: Annotated[str, StringConstraints(max_length=120)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    wording_version: WordingVersion


class WordingExport(Contract):
    wording_version: WordingVersion
    clauses: Annotated[list[Clause], Field(min_length=1)]
