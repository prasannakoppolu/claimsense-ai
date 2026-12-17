# Typed Contracts for the Three Client Systems

The source of truth is the Pydantic models in [`src/claimsense/contracts/`](../../src/claimsense/contracts/). JSON Schemas are exported to [`contracts/schemas/`](../../contracts/schemas/) by `scripts/export_schemas.py`. `tests/test_contracts.py` checks every evaluation fixture and every synthetic record against these models.

## Conventions (all systems)

| Rule | Detail |
|---|---|
| Unknown fields | Rejected (`extra="forbid"`), so a contract change is always a deliberate code change, and stray personal-data fields fail loudly |
| Money | `Decimal`, 2 dp, USD, ≥ 0. Never float |
| Dates | Local wall-clock time in `Policy.timezone` (IANA, default `America/Chicago`). Policy period bounds are **inclusive**. Compared only in code |
| IDs | `CLM-####`, `POL-#####`, `DOC-…`, `ADJ-###` / `SUP-###`, `PM-n.n` / `END-XX` |
| Synthetic marker | Every record has `synthetic: true` (type `Literal[True]`) |
| Auth (co-pilot → data access) | `Authorization: Bearer <service JWT>` plus `X-Acting-User: <user_id>`, so data access re-checks entitlement and audits the human behind the call |
| Tracing | `X-Correlation-Id` on every request; echoed in every response and audit row |
| Errors | `ErrorResponse {code, message, correlation_id}`. It never contains claim data |

## 1. Claims Management System (CMS) — `cms.py`

| Operation | Method / path | Request | Response | Errors |
|---|---|---|---|---|
| Get claim | `GET /cms/claims/{claim_id}` | — | `Claim` | 401, 403, 404 |
| List assigned claims | `GET /cms/claims?assigned_to={user_id}` | — | `ClaimList` | 401, 403 |
| **Write draft decision** (co-pilot) | `PUT /cms/claims/{claim_id}/draft-decision` | `DraftDecisionWrite` + `Idempotency-Key` | `DraftDecisionRecord` | 400, 401, 403, **409**, 422 |
| **Record adjuster decision** (human) | `POST /cms/claims/{claim_id}/adjuster-decision` | `AdjusterDecisionWrite` + `Idempotency-Key` | `AdjusterDecisionRecord` | 400, 401, 403, **409**, 422 |

**`Claim`**: `claim_id`, `policy_id`, `loss_datetime`, `reported_datetime` (≥ loss), `loss_type` (COLLISION | GLASS | THEFT | WEATHER | MECHANICAL | VANDALISM | FIRE), `cover_section` (collision | comprehensive), `location`, `assigned_adjuster` (entitlement source), `region`, `legacy_fraud_score` (0–100, context only), `prior_claims_36m`, `injury_reported`, `repair_estimate_total` (0 when not yet received), `status`, `synthetic`.

**`DraftDecisionWrite`**: `claim_id`, `run_id` (UUID), `outcome`, `outcome_source` (model | deterministic | deterministic_fallback), `reasoning_summary` (≤ 4,000 chars), `citations[]` (`kind`, `ref_id`, `excerpt`), `net_payable_if_covered`, `model_id` (null if deterministic), `prompt_version`, `created_at`.

**`AdjusterDecisionWrite`**: `confirmation_id` (UUID), `claim_id`, `draft_id`, `adjuster_id`, `action` (CONFIRM | OVERRIDE), `final_outcome`, `override_reason` (**required** when OVERRIDE), `decided_at`.

### Idempotency rules: draft decision write (the co-pilot's only write)

| # | Rule |
|---|---|
| D1 | `Idempotency-Key` is required and must equal `str(run_id)`. If missing or mismatched → `400 VALIDATION_ERROR`; nothing is written. |
| D2 | The server stores `(key, SHA-256 of canonical JSON body, response)` for 30 days. |
| D3 | **Same key, same body** → `200` with the stored `DraftDecisionRecord`, `replayed: true`. No new version and no duplicate note. The replay is audited as a replay. |
| D4 | **Same key, different body** → `409 IDEMPOTENCY_CONFLICT`; nothing is written. |
| D5 | **New key for the same claim** (a new run) → creates version *n+1* and marks the previous draft `SUPERSEDED`, in one transaction. History is kept. |
| D6 | If the claim is `CONFIRMED` or `CLOSED` → `409 STATE_CONFLICT`. A draft never overwrites a human decision. |
| D7 | The write sets the claim status to `DRAFT_PENDING_ADJUSTER` only. It can never set `CONFIRMED`, `CLOSED` or release a payment. |
| D8 | Concurrent runs on one claim are serialised by a row lock on the claim. Both are recorded, and the last to commit is the latest version. |
| D9 | Client retries: at most 3, on timeout or 5xx only, with backoff of 0.5 s, 1 s and 2 s plus jitter, **always with the same key**. A 4xx response is never retried. |

### Idempotency rules: adjuster decision write

| # | Rule |
|---|---|
| A1 | `Idempotency-Key` must equal `str(confirmation_id)`. Same key and body → replay (`replayed: true`). Same key with a different body → `409 IDEMPOTENCY_CONFLICT`. |
| A2 | `draft_id` must be the latest non-superseded draft. Otherwise `409 STATE_CONFLICT`, so the adjuster always confirms what they last saw. |
| A3 | Once a claim is `CONFIRMED`, a write with a new key → `409 STATE_CONFLICT`. Re-opening is out of scope. |
| A4 | `adjuster_id` must equal the authenticated user and be entitled to the claim. That check is done in code, not taken from the body. |

## 2. Policy Administration System (PAS) — `pas.py`  (read only)

| Operation | Method / path | Response | Errors |
|---|---|---|---|
| Get policy | `GET /pas/policies/{policy_id}` | `Policy` | 401, 403, 404 |
| Export wording | `GET /pas/wordings/{wording_version}/clauses` | `WordingExport` | 401, 404 |

**`Policy`**: `policy_id`, `wording_version`, `inception` and `expiry` (inclusive; expiry > inception), `timezone`, `named_drivers[]` (≥ 1), `vehicle` (`description`, `vin` matching `SYN` + 14, `actual_cash_value`), `use_class` (SOCIAL_DOMESTIC_COMMUTING | BUSINESS), `deductibles` (`collision`, `comprehensive`), `endorsements[]` (END-PD | END-BU), `status`, `synthetic`.

**`WordingExport`** → `Clause {clause_id, title, text, wording_version}`. It feeds the clause corpus. A corpus update is a new `wording_version`, re-indexed and re-gated (runbook procedure 4).

## 3. Document Store (DMS) — `dms.py`  (read only)

| Operation | Method / path | Response | Errors |
|---|---|---|---|
| List documents | `GET /dms/claims/{claim_id}/documents` | `DocumentList` of `DocumentMeta` | 401, 403, 404 |
| Get document | `GET /dms/documents/{doc_id}` | `Document` | 401, 403, 404 |

**`DocumentMeta`**: `doc_id`, `claim_id`, `type`, `received_at`, `sha256`, `size_bytes` (≤ 5 MB).
**`Document`**: `doc_id`, `claim_id`, `type` (FNOL, POLICE_REPORT, REPAIR_ESTIMATE, PHOTOS, WITNESS_STATEMENT, THIRD_PARTY_DETAILS, MEDICAL_NOTE, MECHANIC_REPORT, TOW_RECEIPT, FINANCE_LETTER, WEATHER_REPORT, DRIVER_LICENSE_SUMMARY), `text` (extracted or OCR text, ≤ 50k chars), `metadata` (e.g. photo `taken`), `trust: "untrusted"`, `synthetic`.

`GET /dms/documents/{doc_id}` checks that the document's `claim_id` is a claim the acting user is entitled to. Knowing a document ID is not enough to read it (cross-record leakage, R-03).

## 4. Co-pilot API and agent outputs — `decision.py`

| Model | Role |
|---|---|
| `PolicyCoverageJudgment`, `FraudConsistencyJudgment`, `SpecialistReferralJudgment` | `output_type`s of the Policy Coverage, Fraud & Consistency and Specialist Referral agents (Agents SDK). Strict schema: every field required, no extra properties (tested). |
| `DeterministicFacts` | Code-computed values with `source: "deterministic"` |
| `AttributedJudgment` | A model judgment with `source: "model"`, `model_id`, `prompt_version`, citations and `citations_verified` |
| `DecisionResponse` | API response. `basis` is a discriminated union of `ModelVerdict` \| `DeterministicRule` \| `DeterministicFallback` (ADR-020); `outcome_source` is derived from it. `requires_adjuster_confirmation: Literal[True]` and `status: DRAFT_PENDING_ADJUSTER` cannot be set otherwise |
| `AuditRecord` | One per call: `user_id`, `action`, `resource`, `result` (GRANTED | DENIED | ERROR), `reason`, `correlation_id`, `run_id` |

## 5. Timeouts and retries (reads)

| Call | Timeout | Retries |
|---|---|---|
| CMS / PAS reads | 2 s | 2 (GET is safe), backoff 0.25 s and 0.5 s |
| DMS reads | 3 s | 2 |
| Each agent | 20 s | 0. On timeout → fallback `ESCALATE` |

## 6. Milestone 4 additions (data access boundary, ADR-022)

| Change | Detail |
|---|---|
| Authentication | `Authorization: Bearer <service JWT>` **and** `X-User-Token: <user JWT>` on every REST call; this replaces the `X-Acting-User` header |
| `GET /cms/claims` | Returns `ClaimRecordList` (full records the user is entitled to) |
| `GET /dms/claims/{claim_id}/documents` | Returns `DocumentBundle` (all documents with content, one call) |
| `GET /dms/documents/{doc_id}` | Entitlement is checked through the document's claim |
| `GET /pas/policies/{policy_id}` | Readable through any claim on the policy that the user is entitled to |
| Adjuster decision replay | The replay comparison excludes `decided_at`, which is server-stamped, so an honest retry is a replay rather than a conflict |
| MCP | `/mcp` (streamable HTTP, user JWT), read-only tools: `list_my_claims`, `get_claim`, `get_claim_policy`, `get_claim_documents` |
| Errors | `UPSTREAM_UNAVAILABLE` (503) when the boundary cannot be reached; never treated as "no data" |
