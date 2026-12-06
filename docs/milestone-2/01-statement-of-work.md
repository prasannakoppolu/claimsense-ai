# Statement of Work — ClaimSense AI Claims Adjudication Co-pilot

**Client:** Northwind Mutual Motor Insurance (fictional) · **Provider:** _<your name>_, Forward Deployed Engineer · **SoW version:** 1.0, 2026-12-03 · **Governing charter:** `docs/milestone-1/01-engagement-charter.md`

## 1. Purpose
Build and hand over a co-pilot that gives a licensed adjuster a first decision on a motor claim (`APPROVE`, `DENY`, `REFER_SIU` or `ESCALATE`) within minutes, together with the reasoning and citations to the evidence relied on. Users who are not entitled to a claim are refused and receive no claim data. A licensed adjuster confirms every outcome.

## 2. Scope
**In scope.** An authenticated data access service over synthetic CMS, PAS and DMS; a deterministic engine (identity, entitlement, policy dates, deductible, net payable, total loss, authority limit); three typed judgment agents on the OpenAI Agents SDK (Policy Coverage, Fraud & Consistency, Specialist Referral); clause retrieval with verified citations; an audit trail; a review and confirmation frontend; containers, CI with an evaluation gate, AWS deployment with dashboard and alarm; runbook and handover pack.

**Out of scope.** Final settlement, payment release, customer communication, injury valuation, changes to the client's legacy fraud score or rule table, connection to real client systems, and any production or personal data. Requests outside scope go through change control (§7).

## 3. Deliverables and timeline (five weeks)
| Week | Milestone | Deliverables | Client inputs |
|---|---|---|---|
| 1 | Discovery and scoping | Charter, RACI, success criteria, `DECISIONS.md`, 20 evaluation cases | Stakeholder interviews; QA Lead labels cases |
| 2 | SoW, pricing, architecture | This SoW, architecture, pricing, risk register, system contracts, synthetic data, AWS account provisioned | SoW signature; integration owner reviews contracts |
| 3 | Production agents | Agents with typed outputs, retrieval with citations, single-command stack, CI gate that blocks the image push | QA Lead reviews 10 drafts |
| 4 | Integration and access control | Deployed data access boundary, auth on every route, two-user access test, audit trail | CISO reviews access evidence |
| 5 | Evaluation and handover | 150-case suite incl. adversarial families, dashboard + alarm, incident drill, runbook, live demo, handover pack | Go/no-go meeting | Each week ends with a status note and a tagged commit; a slip of more than 2 working days is escalated to the VP Claims Operations.

## 4. Acceptance criteria
The client accepts the system when all five criteria below are shown by a first-time user working alone from the deployed system and its documentation, on the commit tagged `final`.

1. **Decision on any claim.** Any claim in the synthetic corpus returns an outcome, reasoning and citations. Coverage citations are clause IDs retrieved in that run.
2. **Refusal on entitlement.** A non-entitled user receives `403` with no claim data, and the refusal appears in the audit trail with user, action and resource.
3. **Attribution.** Every response labels each value `deterministic`, `model` or `deterministic_fallback`.
4. **Reproducible evidence.** The evaluation suite runs in CI on the submitted commit and meets the success criteria: SC-1 accuracy ≥ 90% on held-out cases and 100% on safety-critical cases; SC-2 p95 ≤ 60 s; SC-3 confirmation ≥ 80% with no unconfirmed finals; SC-4 SIU recall ≥ 90% and precision ≥ 75%.
5. **Operability without the author.** The system can be operated from the runbook, observed on the dashboard, and recovered after an induced failure.

**Procedure.** The client has 3 business days after the Week 5 demo to accept or to list specific failures against these criteria. Each listed failure is fixed within 5 business days and re-tested against that criterion only. Silence after 3 business days counts as acceptance.

## 5. Intellectual property
- **Client-owned on full payment:** engagement-specific code, configuration, prompts, evaluation cases, synthetic datasets, and documentation in the capstone repository.
- **Provider-retained:** pre-existing tools, libraries, templates and know-how. The client receives a perpetual, royalty-free, non-exclusive licence to use them as part of the deliverables.
- **Third-party components** stay under their own open-source licences (listed in the handover pack). **Model outputs** are owned by the client, subject to the model provider's terms.

## 6. Data handling
- **Synthetic data only, at every stage.** No production, customer or personally identifiable data is introduced. Names come from a fixed fictional list, VINs start with `SYN`, and phone numbers use the reserved 555-01xx range. Every record carries `synthetic: true`, and the contracts reject unknown fields.
- **Where data lives:** in the client-designated AWS account and region. Data sent to the OpenAI API is limited to synthetic claim content, under the provider's API data-usage terms. No data is used to train models under this SoW.
- **Security controls:** TLS in transit, KMS encryption at rest (RDS, S3), and secrets in AWS Secrets Manager only (never in the repository or images). Least-privilege IAM, with CI using OIDC rather than long-lived keys.
- **Retention and incidents:** audit records are kept for the engagement plus 12 months. On termination, AWS resources are transferred or deleted within 10 business days, with written confirmation. Suspected exposure of non-synthetic data or credentials is reported to the CISO within 24 hours.

## 7. Assumptions, change control and commercials
The client provides: an AWS account with the required quotas; OpenAI API access; 4 hours a week from the Claims QA Lead; 2 adjusters for 2 hours a week; and Head of SIU sign-off on fraud labels. The assumptions in charter §9 apply (authority limit $15,000, total-loss threshold 70%). Any change to scope, criteria or timeline needs a written change request with its impact on cost and schedule, approved by the VP Claims Operations and logged in `DECISIONS.md`.

**Commercials.** A fixed fee of **$70,000**, invoiced 30% on signature, 40% on Week 3 acceptance and 30% on final acceptance. AWS and OpenAI usage is passed through at cost (estimate: about $1,500 over the engagement). Optional post-handover support costs $8,000 a month. The basis is set out in `03-pricing-model.md`.

**Signatures:** VP Claims Operations _______________ · Provider _______________ · Date _______
