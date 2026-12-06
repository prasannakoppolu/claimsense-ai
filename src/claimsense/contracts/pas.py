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
    vin: Annotated[str, StringConstraints(pattern=r"^SYN[A-Z0-9]{14}$")]  # synthetic VINs only
    actual_cash_value: Money


class Deductibles(Contract):
    collision: Money
    comprehensive: Money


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
    synthetic: Literal[True] = True

    @model_validator(mode="after")
    def period_is_ordered(self):
        if self.expiry <= self.inception:
            raise ValueError("expiry must be after inception")
        return self


class Clause(Contract):
    clause_id: ClauseId
    title: Annotated[str, StringConstraints(max_length=120)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    wording_version: WordingVersion


class WordingExport(Contract):
    wording_version: WordingVersion
    clauses: Annotated[list[Clause], Field(min_length=1)]
