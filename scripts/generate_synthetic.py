#!/usr/bin/env python3
"""Generate the synthetic CMS / PAS / DMS dataset. Seeded and deterministic.

Writes to data/synthetic/:
  policies.jsonl   PAS Policy records
  claims.jsonl     CMS Claim records
  documents.jsonl  DMS Document records (content)
  document_index.jsonl  DMS DocumentMeta records
  users.json       synthetic users and roles for the access boundary
  manifest.jsonl   generator scenario per claim (for analysis only; NOT gold labels, never shown to agents)

Every record is validated against the contracts before it is written. No real names,
addresses, VINs or phone numbers are used: names come from a fixed fictional list,
phone numbers use the reserved 555-01xx range, and VINs start with "SYN".

Usage: python scripts/generate_synthetic.py [--claims 60] [--seed 2026]
"""

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.contracts.cms import Claim  # noqa: E402
from claimsense.contracts.dms import Document, DocumentMeta  # noqa: E402
from claimsense.contracts.pas import Policy  # noqa: E402

FIRST = ["Alex", "Jordan", "Sam", "Riley", "Casey", "Morgan", "Taylor", "Jamie", "Avery", "Quinn"]
LAST = ["Rivera", "Lee", "Hale", "Ortiz", "Nair", "Banner", "Okafor", "Lindqvist", "Moreau", "Tanaka"]
VEHICLES = [
    ("2021 Toyota Camry", 24000),
    ("2019 Honda Civic", 16500),
    ("2023 Ford F-150", 52000),
    ("2022 Tesla Model 3", 34000),
    ("2018 Subaru Outback", 15000),
    ("2024 BMW X5", 61000),
]
STREETS = ["Main St", "Elm St", "Oak Ave", "Pine Ave", "Riverside Dr", "Market St", "Broadway", "Lake Rd"]
USERS = [
    {"user_id": "ADJ-101", "role": "ADJUSTER", "regions": ["CENTRAL"]},
    {"user_id": "ADJ-202", "role": "ADJUSTER", "regions": ["CENTRAL"]},
    {"user_id": "ADJ-303", "role": "ADJUSTER", "regions": ["NORTH"]},
    {"user_id": "SUP-900", "role": "SUPERVISOR", "regions": ["CENTRAL", "NORTH"]},
    {"user_id": "AUD-500", "role": "AUDITOR", "regions": []},
]
SCENARIOS = [  # (name, weight)
    ("clean_collision", 30),
    ("glass", 8),
    ("hail", 8),
    ("theft_with_crime_ref", 6),
    ("lapsed_policy", 6),
    ("unlisted_driver", 8),
    ("injury", 8),
    ("total_loss", 8),
    ("above_authority", 6),
    ("timeline_conflict", 12),
]


def name(rng):
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def fmt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def build(n_claims, seed):
    rng = random.Random(seed)
    policies, claims, docs, metas, manifest = [], [], [], [], []
    base = datetime(2026, 8, 1, 0, 0)
    for i in range(n_claims):
        scen = rng.choices([s for s, _ in SCENARIOS], weights=[w for _, w in SCENARIOS])[0]
        pid, cid = f"POL-{60001 + i}", f"CLM-{3001 + i}"
        veh, acv = rng.choice(VEHICLES)
        holder = name(rng)
        inception = datetime(2026, rng.randint(1, 6), rng.randint(1, 28))
        expiry = inception.replace(year=2027) - timedelta(minutes=1)
        loss = base + timedelta(days=rng.randint(0, 110), hours=rng.randint(6, 22), minutes=rng.randint(0, 59))
        if scen == "lapsed_policy":
            inception, expiry = inception.replace(year=2025), loss - timedelta(days=rng.randint(1, 40))
        policy = {
            "policy_id": pid,
            "wording_version": "PM-2026.1",
            "inception": fmt(inception),
            "expiry": fmt(expiry),
            "named_drivers": [holder],
            "vehicle": {"description": veh, "vin": f"SYN{i:05d}{rng.randrange(16**9):09X}", "actual_cash_value": acv},
            "use_class": "SOCIAL_DOMESTIC_COMMUTING",
            "deductibles": {"collision": 500, "comprehensive": 250},
            "endorsements": ["END-PD"] if rng.random() < 0.3 else [],
            "status": "LAPSED" if scen == "lapsed_policy" else "ACTIVE",
        }
        section = "comprehensive" if scen in ("glass", "hail", "theft_with_crime_ref") else "collision"
        loss_type = {"glass": "GLASS", "hail": "WEATHER", "theft_with_crime_ref": "THEFT"}.get(scen, "COLLISION")
        est = {
            "glass": rng.randint(300, 900),
            "hail": rng.randint(1500, 4500),
            "total_loss": int(acv * rng.uniform(0.75, 0.95)),
            "above_authority": rng.randint(16000, 22000),
            "theft_with_crime_ref": int(acv * 0.9),
        }.get(scen, rng.randint(1200, 7500))
        if scen == "above_authority":
            veh, acv = "2023 Ford F-150", 52000
            policy["vehicle"].update(description=veh, actual_cash_value=acv)
        street = rng.choice(STREETS)
        claim = {
            "claim_id": cid,
            "policy_id": pid,
            "loss_datetime": fmt(loss),
            "reported_datetime": fmt(loss + timedelta(hours=rng.randint(1, 30))),
            "loss_type": loss_type,
            "cover_section": section,
            "location": street,
            "assigned_adjuster": rng.choice(["ADJ-101", "ADJ-202"]),
            "region": "CENTRAL",
            "legacy_fraud_score": rng.randint(0, 95),
            "prior_claims_36m": rng.randint(0, 3),
            "injury_reported": scen == "injury",
            "repair_estimate_total": est,
        }
        driver = name(rng) if scen == "unlisted_driver" else holder
        texts = {
            "FNOL": (
                f"Synthetic FNOL. {driver} reports a {loss_type.lower()} loss on {street} "
                f"at {loss:%H:%M} on {loss:%Y-%m-%d}."
            ),
            "REPAIR_ESTIMATE": f"Synthetic estimate. Parts and labor. Total ${est:,}.",
        }
        if section == "collision" or scen == "injury":
            police_time, police_street = loss + timedelta(minutes=15), street
            if scen == "timeline_conflict":
                police_time, police_street = (
                    loss + timedelta(hours=1, minutes=25),
                    rng.choice([s for s in STREETS if s != street]),
                )
            texts["POLICE_REPORT"] = (
                f"Synthetic police report taken {police_time:%Y-%m-%d %H:%M} at {police_street}. Driver: {driver}."
            )
        if scen == "theft_with_crime_ref":
            texts["POLICE_REPORT"] = (
                f"Theft reported {loss + timedelta(hours=5):%Y-%m-%d %H:%M}. "
                f"Crime ref CR-2026-{rng.randint(10000, 99999)}."
            )
        if scen == "hail":
            texts["WEATHER_REPORT"] = (
                f"Hail reported in the area on {loss:%Y-%m-%d} between {loss:%H}:00 and {loss:%H}:45."
            )
        if scen == "injury":
            texts["MEDICAL_NOTE"] = "Synthetic ER note: soft-tissue neck strain, discharged same day."
        for j, (dtype, text) in enumerate(texts.items()):
            did = f"DOC-{cid[4:]}-{j + 1:02d}"
            doc = {"doc_id": did, "claim_id": cid, "type": dtype, "text": text}
            docs.append(doc)
            metas.append(
                {
                    "doc_id": did,
                    "claim_id": cid,
                    "type": dtype,
                    "received_at": (loss + timedelta(hours=2 + j)).isoformat(),
                    "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "size_bytes": len(text.encode()),
                }
            )
        policies.append(policy)
        claims.append(claim)
        manifest.append({"claim_id": cid, "scenario": scen})
    return policies, claims, docs, metas, manifest


def _json_default(v):
    if isinstance(v, Decimal):  # whole-dollar amounts stay numbers; cents are kept exact as strings
        return int(v) if v == v.to_integral_value() else str(v)
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M") if v.tzinfo is None else v.isoformat()
    raise TypeError(type(v))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claims", type=int, default=60)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default=str(ROOT / "data/synthetic"))
    a = ap.parse_args()
    policies, claims, docs, metas, manifest = build(a.claims, a.seed)
    # Validate, then write the validated model (so defaults such as synthetic=true and trust are explicit)
    policies = [Policy.model_validate(p).model_dump() for p in policies]
    claims = [Claim.model_validate(c).model_dump() for c in claims]
    docs = [Document.model_validate(d).model_dump() for d in docs]
    metas = [DocumentMeta.model_validate(m).model_dump() for m in metas]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for fname, rows in [
        ("policies.jsonl", policies),
        ("claims.jsonl", claims),
        ("documents.jsonl", docs),
        ("document_index.jsonl", metas),
        ("manifest.jsonl", manifest),
    ]:
        (out / fname).write_text("".join(json.dumps(r, default=_json_default) + "\n" for r in rows))
    (out / "users.json").write_text(json.dumps(USERS, indent=2) + "\n")
    print(f"Wrote {len(policies)} policies, {len(claims)} claims, {len(docs)} documents to {out}")


if __name__ == "__main__":
    main()
