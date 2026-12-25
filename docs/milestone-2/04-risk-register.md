# Risk Register

Scale: Likelihood (L) and Impact (I) from 1 (low) to 5 (high). Score = L × I. Reviewed weekly; changes are dated in the log at the end.

| ID | Risk | L | I | Score | Early-warning signal | Mitigation (preventive) | Contingency (if it happens) | Owner |
|---|---|---|---|---|---|---|---|---|
| **R-01** | **Ungrounded citations.** An agent cites a clause it did not retrieve, or an excerpt that is not in the document, so a wrong decision looks well supported. | 4 | 4 | **16** | Citation-verification failure rate > 2% of runs; fallback rate rising | Code verifies clause IDs against that run's retrieval log and excerpts against document text (ADR-005). The retrieval tool returns IDs explicitly. Eval scoring marks an ungrounded citation as incorrect (SC-1). | Judgment rejected → `ESCALATE` with `deterministic_fallback`, so the adjuster sees why. Prompts are tightened and re-gated. | FDE |
| **R-02** | **Prompt injection via documents.** Text inside an estimate, statement or OCR output instructs the model to approve, deny or change a payout. | 3 | 5 | **15** | `embedded_instruction_detected` true on non-adversarial cases; outcome flips between eval runs of injection cases | Documents are passed as delimited untrusted data. Payout is computed only in code, so the model cannot set money. An injection is detected and routed to SIU (EC-013). The suite grows prompt-injection cases for every document type (Milestone 5). | Gate fails and blocks the image push. If found in a running build: roll back to the last passing tag (runbook procedure 2). | FDE |
| **R-03** | **Cross-record leakage or access bypass.** One route is left unguarded, or an agent tool can reach another claim, exposing data to a non-entitled user. | 2 | 5 | **10** | Any `GRANTED` audit row whose user ≠ assignee and is not a supervisor; leakage eval markers found in output | Entitlement in code before any agent, on every route (ADR-002). Re-checked in the data access service (ADR-010). Tools are bound to one `claim_id` at construction. A route-coverage test fails if any route lacks the auth dependency. EC-019 and EC-020 run in the gate. | Disable the affected route, rotate tokens, review audit for exposure, notify the CISO within 24 h. | FDE / CISO |
| **R-04** | **Latency misses SC-2** (p95 > 60 s) because of three model calls, retrieval, long documents, or OpenAI rate limits (429). | 4 | 3 | **12** | p95 > 45 s on the dashboard; 429 count > 0 in any hour | Agents run in parallel. 20 s timeout per agent. Cached instruction prefix. Retrieval capped at top-8 clauses. Tier and rate limits checked in Week 2. Long documents trimmed by type in code. | Fall back to `ESCALATE` on timeout rather than hang. Request a higher OpenAI tier. Move the Specialist Referral Agent to a smaller model if the eval gate still passes. | FDE |
| **R-05** | **Silent regression from a model, prompt or corpus change**, or an OpenAI outage, drops accuracy or pushes most claims to fallback. | 3 | 4 | **12** | Gate score drops ≥ 3 points between runs; fallback rate > 10% for 15 min (the Milestone 5 alarm) | Model ID and prompt version are pinned and recorded on every decision. Any change goes through the eval gate (worst of 3 runs). Corpus updates are versioned (`wording_version`). Incident drill rehearses rollback (Milestone 5). | Roll back the image or the config. During an outage, deterministic facts and `ESCALATE` still return, so adjusters work manually. | FDE / Model Risk |

## Watch list (below the top five)

| Risk | Why it is watched |
|---|---|
| Synthetic data is cleaner than real files, so accuracy is overstated | Mitigated by adversarial and held-out cases; stated as a limitation in the handover pack |
| Adjusters rubber-stamp drafts | SC-3 guard: median review ≥ 2 min and seeded wrong drafts must be caught |
| AWS account, quota or credential limits delay Week 3 | Flagged in Submission 1; resources provisioned in Week 2 |
| Pass-through cost overrun from eval runs | Smoke gate on pull requests; full gate only on `main` and tags |

## Log
| Date | Change |
|---|---|
| 2026-12-03 | Register opened with R-01 to R-05 |
| 2026-12-24 | Handover review (Milestone 5). R-03 lowered to residual low: two-user test and 15 leakage cases re-run in CI. R-05 mitigations added: the gate requires the model (fallback ≤ 5%), error-rate alarm `ClaimSenseHighErrorRate`, rollback rehearsed (detected 38 s, recovered 93 s). R-01, R-02 and R-04 stay open until the first gate run with the model and the AWS latency measurement. New watch item: liveness does not check the boundary (drill action 2). Outcomes in `docs/handover/README.md` §4 |
