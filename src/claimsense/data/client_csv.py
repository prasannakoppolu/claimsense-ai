"""Read the client's CSV exports (claims, policies, documents) into the contracts, natively (ADR-031).

The three files are the client's own made-up test data, in the shape their systems export:

    claimsense_claims.csv      one row per claim (CMS)
    claimsense_policies.csv    one row per policy (PAS)
    claimsense_documents.csv   one row per document: type and a one-line description, no text (DMS)

Identifiers are kept exactly as the client writes them (CLM-2024-1800, POL-TXA-88000, alice).
Everything below is a direct reading of a column, a unit conversion, or a fixed lookup table;
anything the files don't say is listed in ASSUMPTIONS and in data/client_sample/README.md.
An unknown incident type, document type or status stops the load: nothing is guessed.
"""

from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from claimsense.contracts.cms import Claim
from claimsense.contracts.dms import Document
from claimsense.contracts.pas import Policy

CLAIMS_CSV = "claimsense_claims.csv"
POLICIES_CSV = "claimsense_policies.csv"
DOCUMENTS_CSV = "claimsense_documents.csv"

# incident_type (the client's label) -> (loss_type, section of cover it falls under).
# Collision cover pays for collision with a vehicle or object (PM-2.1), including potholes and
# rollovers; comprehensive covers the named perils in PM-2.2 (theft, fire, vandalism, hail, flood,
# falling objects). An animal strike is a comprehensive peril on most US motor policies.
INCIDENT_TYPES: dict[str, tuple[str, str]] = {
    "Parking lot collision": ("COLLISION", "collision"),
    "Single-vehicle accident": ("COLLISION", "collision"),
    "T-bone collision": ("COLLISION", "collision"),
    "Rear-end on highway": ("COLLISION", "collision"),
    "Hit and run": ("COLLISION", "collision"),
    "Rollover": ("COLLISION", "collision"),
    "Backing accident": ("COLLISION", "collision"),
    "Multi-vehicle pileup": ("COLLISION", "collision"),
    "Side-swipe": ("COLLISION", "collision"),
    "Low-speed collision": ("COLLISION", "collision"),
    "Underride accident": ("COLLISION", "collision"),
    "Pothole damage": ("COLLISION", "collision"),
    "Animal strike": ("ANIMAL", "comprehensive"),
    "Hail damage": ("WEATHER", "comprehensive"),
    "Storm damage": ("WEATHER", "comprehensive"),
    "Flood damage": ("WEATHER", "comprehensive"),
    "Vandalism": ("VANDALISM", "comprehensive"),
    "Theft recovery": ("THEFT", "comprehensive"),
    "Carjacking": ("THEFT", "comprehensive"),
    "Garage fire": ("FIRE", "comprehensive"),
}

HISTORICAL_STATUSES = {"Approved", "Under Investigation", "Escalated", "Pending Review"}
POLICY_STATUS = {"Active": "ACTIVE", "Expired": "LAPSED", "Cancelled": "CANCELLED"}
# Policy IDs carry a state code; regions follow it. TXA (Texas) is in the SOUTH region.
REGION_BY_STATE_CODE = {"TXA": "SOUTH"}

ASSUMPTIONS = (
    "Loss time is not recorded: incident_date is read as 00:00 local time on that day.",
    "Policy periods are dates: inception 00:00 on policy_start, expiry 23:59 on policy_end (inclusive).",
    "Policy wording is not recorded: every policy is read against PM-2026.1, the only wording in the corpus.",
    "Use class is not recorded: SOCIAL_DOMESTIC_COMMUTING. No endorsements.",
    "The policyholder is the only named driver.",
    "Region comes from the policy ID's state code (TXA -> SOUTH).",
    "fraud_risk_score (0-1) is shown as legacy_fraud_score 0-100. Context only, as before (ADR-006).",
    "prior_claims_12mo is kept as prior_claims_12m; the 36-month count is not recorded.",
    "Every claim is loaded as OPEN so the co-pilot can draft it; claim_status is kept as historical_status.",
    "Documents have no text in the export: each document's text is its one-line description.",
    "Timezone America/Chicago (Texas).",
)


class ClientDataError(ValueError):
    """A row the loader can't read without guessing."""


def is_client_dataset(data_dir: Path) -> bool:
    return (data_dir / CLAIMS_CSV).exists()


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            {k.strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh) if any(row.values())
        ]


def _yes_no(value: str, column: str, row_id: str) -> bool:
    if value not in {"Yes", "No"}:
        raise ClientDataError(f"{row_id}: {column} must be Yes or No, got {value!r}")
    return value == "Yes"


def _money(value: str) -> Decimal | None:
    return None if value in {"", "N/A"} else Decimal(value).quantize(Decimal("0.01"))


def _date(value: str, hour: int = 0, minute: int = 0) -> datetime:
    return datetime.fromisoformat(value).replace(hour=hour, minute=minute, second=0, microsecond=0)


def read_policies(path: Path) -> list[Policy]:
    out = []
    for r in _rows(path):
        pid = r["policy_id"]
        if r["policy_status"] not in POLICY_STATUS:
            raise ClientDataError(f"{pid}: unknown policy_status {r['policy_status']!r}")
        collision = _yes_no(r["collision_coverage"], "collision_coverage", pid)
        comprehensive = _yes_no(r["comprehensive_coverage"], "comprehensive_coverage", pid)
        out.append(
            Policy(
                policy_id=pid,
                wording_version="PM-2026.1",
                inception=_date(r["policy_start"]),
                expiry=_date(r["policy_end"], 23, 59),
                timezone="America/Chicago",
                named_drivers=[f"{r['holder_first']} {r['holder_last']}"],
                vehicle={
                    "description": f"{r['vehicle_year']} {r['vehicle_make']} {r['vehicle_model']}",
                    "vin": r["vehicle_vin"],
                    "actual_cash_value": Decimal(r["vehicle_acv_usd"]),
                },
                use_class="SOCIAL_DOMESTIC_COMMUTING",
                deductibles={
                    "collision": _money(r["collision_deductible_usd"]),
                    "comprehensive": _money(r["comprehensive_deductible_usd"]),
                },
                endorsements=[],
                status=POLICY_STATUS[r["policy_status"]],
                collision_cover=collision,
                comprehensive_cover=comprehensive,
                coverage_type=r["coverage_type"],
                liability_limit=r["liability_limit"],
                medpay_limit=_money(r["medpay_limit_usd"]),
            )
        )
    return out


def read_claims(path: Path) -> list[Claim]:
    out = []
    for r in _rows(path):
        cid = r["claim_id"]
        if r["incident_type"] not in INCIDENT_TYPES:
            raise ClientDataError(f"{cid}: unknown incident_type {r['incident_type']!r}; add it to INCIDENT_TYPES")
        if r["claim_status"] not in HISTORICAL_STATUSES:
            raise ClientDataError(f"{cid}: unknown claim_status {r['claim_status']!r}")
        state = r["policy_id"].split("-")[1] if r["policy_id"].count("-") == 2 else ""
        if state not in REGION_BY_STATE_CODE:
            raise ClientDataError(f"{cid}: no region for policy {r['policy_id']!r}")
        loss_type, section = INCIDENT_TYPES[r["incident_type"]]
        reported = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).replace(tzinfo=None)
        out.append(
            Claim(
                claim_id=cid,
                policy_id=r["policy_id"],
                loss_datetime=_date(r["incident_date"]),
                reported_datetime=reported,
                loss_type=loss_type,
                cover_section=section,
                location=None,
                assigned_adjuster=r["assigned_adjuster"],
                region=REGION_BY_STATE_CODE[state],
                legacy_fraud_score=round(float(r["fraud_risk_score"]) * 100),
                prior_claims_12m=int(r["prior_claims_12mo"]),
                injury_reported=_yes_no(r["injuries_reported"], "injuries_reported", cid),
                repair_estimate_total=Decimal(r["repair_estimate_usd"]),
                status="OPEN",
                incident_type=r["incident_type"],
                incident_description=r["incident_description"],
                damage_description=r["damage_description"],
                police_report_filed=_yes_no(r["police_report_filed"], "police_report_filed", cid),
                vehicle_vin=r["vehicle_vin"],
                historical_status=r["claim_status"],
            )
        )
    return out


def read_documents(path: Path) -> list[Document]:
    out = []
    for r in _rows(path):
        out.append(
            Document(
                doc_id=r["document_id"],
                claim_id=r["claim_id"],
                type=r["document_type"],
                text=r["description"],
                metadata={
                    "upload_date": r["upload_date"],
                    "page_count": r["page_count"],
                    "ocr_status": r["ocr_status"],
                    "uploaded_by": r["uploaded_by"],
                },
            )
        )
    return out


def read_client_dataset(data_dir: Path) -> tuple[list[Claim], list[Policy], list[Document]]:
    claims = read_claims(data_dir / CLAIMS_CSV)
    policies = read_policies(data_dir / POLICIES_CSV)
    documents = read_documents(data_dir / DOCUMENTS_CSV)
    known = {p.policy_id for p in policies}
    missing = sorted({c.policy_id for c in claims} - known)
    if missing:
        raise ClientDataError(f"claims refer to policies not in {POLICIES_CSV}: {missing}")
    claim_ids = {c.claim_id for c in claims}
    orphans = sorted({d.claim_id for d in documents} - claim_ids)
    if orphans:
        raise ClientDataError(f"documents refer to claims not in {CLAIMS_CSV}: {orphans}")
    return claims, policies, documents
