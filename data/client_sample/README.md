# Client sample dataset

The client's own **made-up test data**, in the shape their systems export. It is committed as supplied; nothing here is production or personal data.

| File | System | Rows |
|---|---|---|
| `claimsense_claims.csv` | CMS: one row per claim, including the client's past status | 20 |
| `claimsense_policies.csv` | PAS: one row per policy, including which sections of cover were bought | 15 |
| `claimsense_documents.csv` | DMS: document type and a one-line description (no document text) | 74 |
| `users.json` | Personas for testing: alice, bob, carol, david, eve (adjusters, the names in the export), frank (supervisor) and grace (auditor), both added for testing | 7 |
| `demo_tour.json` | The demo console's guided tour for this dataset | |

## Using it

```bash
make up-client        # the stack serves this folder (CLAIMSENSE_DATASET=client_sample)
make ui-client        # demo console on http://localhost:8080
make backtest         # co-pilot vs past status, claim by claim -> docs/client-sample/backtest.md
```

Any service reads it directly: `CLAIMSENSE_DATA_DIR=data/client_sample`. A folder holding `claimsense_claims.csv` is read by `src/claimsense/data/client_csv.py`; a folder holding `claims.jsonl` is read as the generated set.

## How the files are read (ADR-031)

Identifiers stay exactly as the client writes them: `CLM-2024-1800`, `POL-TXA-88000`, `DOC-00001`, `alice`. The contracts accept both these and the generated set's formats.

| Column(s) | Becomes | Notes |
|---|---|---|
| `incident_type` | `loss_type` + `cover_section`, via a fixed table | e.g. Hail damage → WEATHER / comprehensive; Animal strike → ANIMAL / comprehensive; Pothole damage → COLLISION / collision. An unknown type stops the load. |
| `collision_coverage`, `comprehensive_coverage` | `collision_cover`, `comprehensive_cover` | Liability-only policies buy neither; their deductibles are `N/A` → none. |
| `claim_status` | `historical_status` | Context and evaluation only. Never shown to the agents, never an input to the decision. Every claim loads as OPEN. |
| `incident_description`, `damage_description` | Claim fields of the same name | The claimant's words: shown to the agents as untrusted data, and checked by the injection detector. |
| `fraud_risk_score` (0–1) | `legacy_fraud_score` (0–100) | Context only (ADR-006). |
| `prior_claims_12mo` | `prior_claims_12m` | The 36-month count isn't recorded. |
| `policy_status` | `status` (Active → ACTIVE, Expired → LAPSED) | Cover is still decided by the dates, in code. |
| Document `description` | Document `text` | The export has no document text. `upload_date`, `page_count`, `ocr_status` and `uploaded_by` are kept as metadata. |

Where the files are silent, the loader assumes the following (also listed in the backtest report):

- Loss time is 00:00 on `incident_date`.
- Policies run from 00:00 on `policy_start` to 23:59 on `policy_end`.
- Every policy uses wording PM-2026.1, with use class social, domestic and commuting, and no endorsements.
- The holder is the only named driver.
- The region is SOUTH, taken from the policy ID's TXA state code.
- The timezone is America/Chicago.

## What the data shows

- **CLM-2024-2530** and **CLM-2024-2822** are marked Approved, but both policies had ended before the loss date. The co-pilot denies them in code (PM-1.2).
- **CLM-2024-2019, -2238, -2676 and -3114** are own-damage losses on liability-only policies. The co-pilot denies them in code: PM-2.1 for collision, PM-2.2 for comprehensive.
- With one-line document descriptions, the agents have little to quote. A referral to SIU needs conflicting evidence the co-pilot can cite (SC-4), so the claims under investigation are expected to go to a person (ESCALATE) rather than to SIU.

Seventeen of the claims are evaluation cases EC-151 to EC-167 (family `client_sample`). Their gold labels were written by hand from the past status and the wording; the rationale on each case says where the wording overrules the past status. The three Pending Review claims that no code rule settles (CLM-2024-2165, -2384, -2895) are in the backtest only.
