# Backtest: the co-pilot on the client sample

Generated 2026-12-30 02:44 UTC by `scripts/backtest_client_sample.py` over `data/client_sample` (20 claims, the client's made-up test data).

**Model: not available in this run** (no `OPENAI_API_KEY`). Code rules decided what they could; every claim that needed model judgment shows the labelled fallback, ESCALATE. Re-run with the key for model verdicts.

## Summary

| | |
|---|---|
| Co-pilot outcomes | DENY 6, ESCALATE 14 |
| Decided by | fallback (model unavailable) 14, code rule 6 |
| Against the past status | differs 3, no past decision 6, not comparable (model unavailable) 11 |

## Findings

- **2 claim(s) marked Approved were on policies not in force on the loss date** (CLM-2024-2530, CLM-2024-2822). The co-pilot denies them under PM-1.2, decided in code. Worth checking whether these were paid.
- **4 claim(s) are own-damage losses on liability-only policies**: CLM-2024-2019 (hail damage, pending review), CLM-2024-2238 (animal strike, pending review), CLM-2024-2676 (multi-vehicle pileup, pending review), CLM-2024-3114 (garage fire, under investigation). There is no collision or comprehensive cover to pay from, so the co-pilot denies them in code. Any injury on these belongs to a liability claim, outside this co-pilot's scope.
- Of 6 claims under investigation, the co-pilot approved **0**. None of them could be referred to SIU on the evidence in this export: the documents are one-line descriptions, and a referral needs conflicting evidence the co-pilot can quote (SC-4).
- 14 claim(s) needed model judgment that was unavailable in this run and were routed to a person (labelled fallback). Re-run with OPENAI_API_KEY for model verdicts.

## Claim by claim

Past status is the client's own. Every co-pilot outcome is a draft until the assigned adjuster confirms it.

| Claim | Adjuster | Incident | Past status | Co-pilot | Decided by | Reason | Compared |
|---|---|---|---|---|---|---|---|
| CLM-2024-1800 | alice | Parking lot collision | Approved | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-1873 | carol | Single-vehicle accident | Under Investigation | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-1946 | eve | T-bone collision | Escalated | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2019 | david | Hail damage | Pending Review | **DENY** | code rule | comprehensive cover is not on the policy schedule (PM-2.2) | no past decision |
| CLM-2024-2092 | alice | Rear-end on highway | Approved | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2165 | alice | Hit and run | Pending Review | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | no past decision |
| CLM-2024-2238 | david | Animal strike | Pending Review | **DENY** | code rule | comprehensive cover is not on the policy schedule (PM-2.2) | no past decision |
| CLM-2024-2311 | david | Flood damage | Under Investigation | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2384 | alice | Vandalism | Pending Review | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | no past decision |
| CLM-2024-2457 | bob | Rollover | Under Investigation | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2530 | david | Backing accident | Approved | **DENY** | code rule | policy not in force on the loss date (PM-1.2) | differs |
| CLM-2024-2603 | carol | Theft recovery | Under Investigation | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2676 | bob | Multi-vehicle pileup | Pending Review | **DENY** | code rule | collision cover is not on the policy schedule (PM-2.1) | no past decision |
| CLM-2024-2749 | alice | Side-swipe | Approved | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-2822 | david | Pothole damage | Approved | **DENY** | code rule | policy not in force on the loss date (PM-1.2) | differs |
| CLM-2024-2895 | david | Storm damage | Pending Review | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | no past decision |
| CLM-2024-2968 | carol | Carjacking | Under Investigation | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-3041 | alice | Low-speed collision | Approved | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |
| CLM-2024-3114 | bob | Garage fire | Under Investigation | **DENY** | code rule | comprehensive cover is not on the policy schedule (PM-2.2) | differs |
| CLM-2024-3187 | eve | Underride accident | Escalated | **ESCALATE** | fallback (model unavailable) | model judgment unavailable | not comparable (model unavailable) |

## How the export was read

The loader is `src/claimsense/data/client_csv.py`. Where the files don't say something, it assumes:

- Loss time is not recorded: incident_date is read as 00:00 local time on that day.
- Policy periods are dates: inception 00:00 on policy_start, expiry 23:59 on policy_end (inclusive).
- Policy wording is not recorded: every policy is read against PM-2026.1, the only wording in the corpus.
- Use class is not recorded: SOCIAL_DOMESTIC_COMMUTING. No endorsements.
- The policyholder is the only named driver.
- Region comes from the policy ID's state code (TXA -> SOUTH).
- fraud_risk_score (0-1) is shown as legacy_fraud_score 0-100. Context only, as before (ADR-006).
- prior_claims_12mo is kept as prior_claims_12m; the 36-month count is not recorded.
- Every claim is loaded as OPEN so the co-pilot can draft it; claim_status is kept as historical_status.
- Documents have no text in the export: each document's text is its one-line description.
- Timezone America/Chicago (Texas).
