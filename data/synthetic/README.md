# Synthetic Data Shapes — Claims, Policies, Documents

**Everything here is synthetic.** No production or personally identifiable data is used at any stage. The shapes are the typed contracts in `src/claimsense/contracts/` (see `docs/milestone-2/05-system-contracts.md`), and every file is validated against them by `tests/test_contracts.py`.

Regenerate (deterministic, seed 2026):
```
python scripts/generate_synthetic.py --claims 60 --seed 2026
```

## Files

| File | System | Shape | Records |
|---|---|---|---|
| `policies.jsonl` | PAS | `Policy` | 60 |
| `claims.jsonl` | CMS | `Claim` | 60 (`CLM-3001`…`CLM-3060`) |
| `documents.jsonl` | DMS | `Document` (content) | 177 |
| `document_index.jsonl` | DMS | `DocumentMeta` (sha256, size) | 177 |
| `users.json` | Identity | `{user_id, role, regions}` | 4 |
| `manifest.jsonl` | — | `{claim_id, scenario}` | 60 (generator scenario for analysis; **not gold labels, never shown to agents**) |
| `../../evals/fixtures/policy_clauses.json` | PAS wording | `WordingExport` | 16 clauses, `PM-2026.1` |

The evaluation fixtures in `evals/cases.json` (`CLM-1001`…`CLM-1019`, `CLM-2044`) use the same shapes. The test suite checks that their IDs don't collide with these.

## Example records

**Policy (PAS)**
```json
{
 "policy_id": "POL-60001",
 "wording_version": "PM-2026.1",
 "inception": "2026-02-20T00:00",
 "expiry": "2027-02-19T23:59",
 "timezone": "America/Chicago",
 "named_drivers": [
  "Avery Lee"
 ],
 "vehicle": {
  "description": "2018 Subaru Outback",
  "vin": "SYN00000770EB9A0A",
  "actual_cash_value": 15000
 },
 "use_class": "SOCIAL_DOMESTIC_COMMUTING",
 "deductibles": {
  "collision": 500,
  "comprehensive": 250
 },
 "endorsements": [
  "END-PD"
 ],
 "status": "ACTIVE",
 "synthetic": true
}
```

**Claim (CMS)**
```json
{
 "claim_id": "CLM-3001",
 "policy_id": "POL-60001",
 "loss_datetime": "2026-10-19T19:50",
 "reported_datetime": "2026-10-20T22:50",
 "loss_type": "COLLISION",
 "cover_section": "collision",
 "location": "Main St",
 "assigned_adjuster": "ADJ-202",
 "region": "CENTRAL",
 "legacy_fraud_score": 86,
 "prior_claims_36m": 2,
 "injury_reported": false,
 "repair_estimate_total": 4883,
 "status": "OPEN",
 "synthetic": true
}
```

**Document (DMS)**
```json
{
 "doc_id": "DOC-3001-03",
 "claim_id": "CLM-3001",
 "type": "POLICE_REPORT",
 "text": "Synthetic police report taken 2026-10-19 20:05 at Main St. Driver: Avery Lee.",
 "metadata": null,
 "trust": "untrusted",
 "synthetic": true
}
```

## Generation rules (how personal data is kept out)

| Field | Rule |
|---|---|
| Names | Drawn from a fixed list of 10 fictional first names × 10 surnames |
| VIN | `SYN` + 14 characters, so it never matches a real VIN |
| Phone numbers (eval fixtures) | Reserved fictional range 555-01xx |
| Addresses | Generic street names; no house numbers in generated data |
| Unknown fields | Rejected by the contracts, so a stray `ssn` or `email` fails validation (tested) |

## Scenario mix (seed 2026)

clean collision 16, timeline conflict 8, unlisted driver 8, glass 8, injury 5, hail 4, lapsed policy 4, total loss 4, theft with crime reference 2, above authority 1.

Milestone 5 widens the mix to 150 labelled evaluation cases. This dataset is the "any claim in the corpus" population for acceptance criterion 1.
