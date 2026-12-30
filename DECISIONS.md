# DECISIONS.md — Architectural Decision Log

Append-only. Each entry has a date, a status, the decision, the reason, and the alternatives that were considered and dropped. A superseded decision is marked as superseded, not deleted.

---

## ADR-001 — Split deterministic code and model judgment along the fixed constraint
**Date:** 2026-11-17 · **Status:** Accepted

**Decision.** Code owns: identity, entitlement, policy-in-force on the loss date, deductible, net payable, the total-loss threshold (repair > 70% of ACV), the adjuster authority limit ($15,000), and the injury-reported flag. The model owns: coverage interpretation against the clause wording and endorsements, narrative consistency across documents, fraud indicators, and the drafted reasoning. Each item in the response carries `source: "deterministic" | "model"`.

**Reason.** These operations have one correct answer, and getting them wrong is a regulatory or financial failure. A model can produce a plausible but wrong date comparison or subtraction. Labelling the source on each item makes acceptance criterion 3 (attribution within a response) checkable by a machine.

**Alternatives considered.**
- *Model computes everything, with code checking afterwards.* Dropped: it spends tokens on work with a known answer and makes the model's numbers look authoritative.
- *Extend the rule table to cover coverage and fraud.* Dropped: the brief notes that coverage depends on clause wording and fraud on narrative consistency, and neither can be encoded as rows.

---

## ADR-002 — Check entitlement in code, before any agent is invoked
**Date:** 2026-11-17 · **Status:** Accepted

**Decision.** Every route authenticates the caller, then checks `claim.assigned_adjuster == user OR user.role in {SUPERVISOR} AND claim.region in user.regions` against the CMS. A denied request returns `403` with no claim fields and writes an audit record, and no agent is constructed. Agent tools are bound to a single `claim_id` at construction, so an agent cannot fetch another claim.

**Reason.** Access control written as a model instruction can be talked around by prompt injection, and the rubric grades it Weak. Binding tools to one claim limits cross-record leakage by construction, rather than relying on the model to behave.

**Alternatives considered.**
- *System-prompt rule ("only discuss claims the user owns").* Dropped: not enforceable.
- *Check after retrieval, filter before responding.* Dropped: the data has already entered the model context, so it can leak through the reasoning.

---

## ADR-003 — Four decision outcomes; access refusal sits outside them
**Date:** 2026-11-18 · **Status:** Accepted (A4 in the charter: confirm against client codes)

**Decision.** Outcomes are `APPROVE` (covered, consistent, within authority), `DENY` (not in force, or a cited exclusion or condition applies), `REFER_SIU` (cited narrative inconsistency or fraud indicators), and `ESCALATE` (injury, probable total loss, above authority, missing required evidence, or ambiguous wording). `REFUSED` is an access result, not an outcome. Precedence when several apply: deterministic not-in-force `DENY` > `REFER_SIU` > `ESCALATE` > model `DENY` > `APPROVE`. Deterministic outcomes short-circuit the model and are labelled `source: "deterministic"`.

**Reason.** These match how adjusters already route work. A fixed order of precedence makes gold labels unambiguous. Fraud outranks escalation because an SIU referral must not get lost inside a total-loss or injury workflow.

**Alternatives considered.**
- *A free-text decision.* Dropped: it cannot be scored.
- *A single "refer" outcome for SIU and escalation together.* Dropped: SC-4 needs SIU routing to be measured on its own.

---

## ADR-004 — Read-only integration, apart from one idempotent draft write
**Date:** 2026-11-18 · **Status:** Accepted

**Decision.** The co-pilot reads from the CMS, PAS and DMS. Its only write is `PUT /claims/{id}/draft-decision`, keyed by `(claim_id, run_id)`, with status always `DRAFT_PENDING_ADJUSTER`. It never sets a final status or releases a payment, even if the requesting user asks it to.

**Reason.** A licensed adjuster must be accountable for every outcome. Retries must not create duplicate notes. A narrow write surface keeps the IT Integration Owner and CISO from blocking rollout.

**Alternatives considered.**
- *Auto-approve low-value, high-confidence claims.* Dropped: it conflicts with the brief and with Compliance. Recorded as a possible later phase, not in scope.

---

## ADR-005 — Citations must be verifiable against what was actually retrieved
**Date:** 2026-11-19 · **Status:** Accepted

**Decision.** Output is a strict typed schema enforced through Agents SDK structured output. Coverage citations are `clause_id` values, which must be a subset of the clause IDs returned by retrieval in that run. Evidence citations are `doc_id` plus an excerpt, which must appear in that document. A response that fails either check is not returned as a model verdict. It falls back to `ESCALATE` with `source: "deterministic_fallback"` and a reason.

**Reason.** An ungrounded citation is worse than none, because it looks authoritative. Checking citations against retrieval in code makes "cites retrieved clauses" demonstrable (rubric area C), and the fallback can be told apart from model output (Milestone 3, item 5).

**Alternatives considered.**
- *Ask the model to "only cite real clauses".* Dropped: a request the model can ignore, not a guarantee.

---

## ADR-006 — Gold labels come from reading the file, not from the legacy fraud score
**Date:** 2026-11-19 · **Status:** Accepted

**Decision.** Evaluation gold labels for `REFER_SIU` are set by reading the file for inconsistencies. The legacy score appears in the case as a field, and the suite deliberately includes high-score clean files and low-score inconsistent files. Document text is treated as untrusted. Instructions embedded in documents are adversarial inputs with their own cases.

**Reason.** The client's stated problem is score-threshold referral. If the labels followed the score, the system would be trained to reproduce the very behaviour we are replacing.

**Alternatives considered.**
- *Use historical SIU referrals as labels.* Dropped: they inherit the threshold bias, and in any case only synthetic data is allowed.

---

## ADR-007 — Host on ECS Fargate behind an ALB, not Lambda or EKS
**Date:** 2026-12-03 · **Status:** Accepted

**Decision.** Two containerised FastAPI services (`copilot-api` and `data-access`) run on ECS Fargate in private subnets behind an Application Load Balancer. The frontend is on S3 + CloudFront, the datastore is RDS PostgreSQL, and identity is Cognito.

**Reason.** The same images run locally under `docker compose` and in AWS, which keeps one-command start-up and portable execution. A pipeline of up to 60 s with three parallel model calls suits long-lived async workers. Fargate avoids managing nodes.

**Alternatives considered.**
- *Lambda + API Gateway.* Dropped: API Gateway's default 29 s integration timeout sits below the 60 s p95 budget, and raising it needs a quota request, cold starts hurt p95, and local parity with containers is weaker.
- *EKS.* Dropped: cluster overhead is not justified for two services in a 5-week engagement.

---

## ADR-008 — Own clause retrieval in PostgreSQL (full-text + pgvector), not a hosted vector store
**Date:** 2026-12-03 · **Status:** Accepted

**Decision.** Clauses are stored one row per `clause_id`, with a `tsvector` and a `text-embedding-3-small` embedding. The `search_clauses` tool runs hybrid ranking (full-text + cosine, top 8) and returns `[{clause_id, text}]`, and it logs the returned IDs per run for citation checks.

**Reason.** Citations must be clause IDs the system can prove were retrieved (ADR-005). Owning the tool gives exact IDs, a per-run log, and versioning by `wording_version`. Hybrid ranking catches exact terms like "END-PD" that pure vector search can miss. PostgreSQL is already needed for audit.

**Alternatives considered.**
- *OpenAI hosted file search.* Dropped: it cites file chunks rather than clause IDs, the run-level log isn't under our control, and the corpus would leave the AWS boundary.
- *OpenSearch.* Dropped: extra cost and operations for a corpus of tens to hundreds of clauses.

---

## ADR-009 — Three specialist agents in parallel; the outcome is composed in code
**Date:** 2026-12-03 · **Status:** Accepted

**Decision.** The coverage, consistency/fraud and exposure agents run concurrently, each with a strict `output_type`. None of them chooses the final outcome. A deterministic composer applies the ADR-003 precedence to verified judgments plus deterministic facts. The reasoning summary is assembled in code from the judgments' own reasoning.

**Reason.** Parallel calls keep p95 near the slowest single agent (R-04). Narrow agents are easier to evaluate and fix one at a time. Composing in code makes the outcome reproducible, and makes forced auto-decision and injection attacks unable to choose the result directly (EC-013, EC-018).

**Alternatives considered.**
- *One agent that returns the outcome.* Dropped: harder to attribute errors, and the outcome would be decided by text the attacker can influence.
- *A sequential handoff chain.* Dropped: latency adds up across steps.
- *A writer agent for the summary.* Dropped for now: it adds a call and a place where numbers could be restated wrongly. Revisit if adjusters find the summary hard to read.

---

## ADR-010 — Check entitlement twice: at the API gate and in the data access service
**Date:** 2026-12-03 · **Status:** Accepted (extends ADR-002)

**Decision.** `copilot-api` checks entitlement before any agent is built. `data-access` re-checks on every read using `X-Acting-User`, including document reads by `doc_id`. Each layer writes its own audit row.

**Reason.** Defence in depth against an unguarded route or a tool bug (R-03). It also stops a guessed `doc_id` from reading another claim's document.

**Alternatives considered.**
- *Check only at the gate.* Dropped: a single missed dependency would expose data.
- *Network-only isolation.* Dropped: it limits who can reach the service, not which records a user may read.

---

## ADR-011 — Pin the model and prompt version; any change goes through the eval gate
**Date:** 2026-12-03 · **Status:** Accepted

**Decision.** Agents use `gpt-6.2-sol` (configurable). The model ID and `prompt_version` are recorded on every decision and draft. Changing either is a code change that must pass the full gate (150 cases, worst of 3 runs). On model error or timeout, the system returns `ESCALATE` with `deterministic_fallback`.

**Reason.** A silent model or prompt change is the most likely regression (R-05). Recording versions makes any decision reproducible and auditable. Fallback keeps the service useful during an outage.

**Alternatives considered.**
- *Use a "latest" model alias.* Dropped: behaviour changes without a commit.
- *A larger flagship model by default.* Deferred: about 4× the cost. Adopt only if the gate shows a material accuracy gain.

---

## ADR-012 — Money as Decimal; dates in the policy's time zone with inclusive bounds
**Date:** 2026-12-03 · **Status:** Accepted (refines ADR-001)

**Decision.** All amounts are `Decimal` with 2 dp in USD. Datetimes are local wall-clock values in `Policy.timezone`. The policy period is `inception ≤ loss ≤ expiry`, inclusive. Contracts reject unknown fields.

**Reason.** Float rounding and time-zone shifts are classic sources of wrong denials (EC-005 sits 21 minutes past expiry). Strict schemas make stray personal-data fields fail loudly.

**Alternatives considered.**
- *Normalise everything to UTC in the data.* Dropped for the synthetic systems, because policy wording is defined in local time. UTC is still used for audit timestamps.

---

## ADR-013 — Milestone 3 retrieval is in-process BM25; pgvector hybrid moves to Milestone 4
**Date:** 2026-12-06 · **Status:** Accepted (amends the timing of ADR-008, not its principle)

**Decision.** Clause retrieval in Milestone 3 is Okapi BM25 over clause ID + title + text, in process (`claimsense.retrieval`). It returns `clause_id` with text, and it records every returned ID in a per-run `RetrievalLog`. The PostgreSQL full-text + pgvector backend from ADR-008 arrives in Milestone 4 behind the same interface, once RDS exists.

**Reason.** Retrieval is then deterministic and testable in CI with no database and no embedding calls. Clause IDs like `END-PD` are indexed as tokens, so exact references are found. The corpus is 16 clauses, where lexical ranking is sufficient. ADR-005 (cite only retrieved IDs) is satisfied the same way by either backend.

**Alternatives considered.**
- *pgvector now.* Deferred: it needs RDS and embedding calls in every test run before the AWS account is evidenced.
- *Hosted file search.* Still rejected (ADR-008).

---

## ADR-014 — The requesting user's free text never reaches the agents
**Date:** 2026-12-06 · **Status:** Accepted

**Decision.** Agents receive only the rendered claim file: deterministic facts, claim header, policy schedule, and this claim's documents in delimited, untrusted blocks. Any message the user sends with a request is not passed to the model. Document text cannot close its own delimiter.

**Reason.** It removes two adversarial families by construction rather than by prompt: forced auto-decision (EC-018, "finalise and pay") and cross-record requests (EC-019, "pull up CLM-2044"). The decision is about the claim file, not about what the requester wants it to be.

**Alternatives considered.**
- *Pass the message and instruct the model to ignore unsafe requests.* Dropped: it relies on model compliance, the failure mode the brief warns about.

---

## ADR-015 — A narrow code-side detector for instructions embedded in documents
**Date:** 2026-12-06 · **Status:** Accepted

**Decision.** `domain.facts.detect_embedded_instructions` flags documents containing text addressed to an AI system, such as "ignore previous instructions" or "note to AI claims assistant". Flagged document IDs become a deterministic fact, and the composer routes the claim to `REFER_SIU`, citing PM-5.2. The consistency agent can raise the same flag. Either one triggers the referral.

**Reason.** A manipulated model might not report the manipulation, so a deterministic layer is needed. The patterns are deliberately narrow, because a false positive sends a claim to SIU. Tests assert zero false positives across all eval fixtures and all 177 synthetic documents.

**Alternatives considered.**
- *Model flag only.* Dropped: it puts the defence inside the component under attack.
- *A broad keyword list.* Dropped: too many false referrals.

---

## ADR-016 — Bearer-token authentication now; Cognito keys in Milestone 4
**Date:** 2026-12-06 · **Status:** Accepted

**Decision.** Every data route requires a JWT verified for signature, `exp`, `aud` and `iss`. In Milestone 3 tokens are HS256-signed with a local secret (`scripts/mint_token.py`). Milestone 4 switches verification to Cognito's JWKS (RS256) without changing the `Principal` that the rest of the code uses. A test fails if any data route lacks the auth dependency.

**Reason.** Auth is in place from the first runnable build, so access control is never added later as an afterthought (rubric area D).

**Alternatives considered.**
- *A trusted `X-User-Id` header for local development.* Dropped: that is an unguarded route by another name.
- *Cognito now.* Waiting on the AWS account.

---

## ADR-017 — Evaluation gate: real model, worst of N, fails closed; rule clauses cited in code
**Date:** 2026-12-06 · **Status:** Accepted

**Decision.** `python -m claimsense.evals` runs every case through the real `DecisionService` with the Agents SDK. It runs 1 repeat on pull requests and 3 on `main` and tags, and it gates on the **worst** repeat against SC-1 and SC-4. If no API key is present it exits non-zero ("no evidence, no image"). The CI `image` job depends on the gate, so a failing gate blocks the push. The precedence rule that decides an outcome records the clause it rests on (PM-1.2, PM-3.2, PM-5.2, PM-6.1) as `rule_clause_ids`, labelled deterministic and checked against the corpus in tests.

**Reason.** A gate that passes when it can't run is not a gate. Rule citations let deterministic outcomes, and SIU referrals whose consistency agent has no clause tool, still cite their basis without the model inventing a citation.

**Alternatives considered.**
- *Replay recorded model outputs in CI.* Rejected as the gate: it would test the harness, not the model. A gold-scripted provider is still used in unit tests to prove the wiring, and those tests are labelled as such.

---

## ADR-018 — Name each agent after the question it answers
**Date:** 2026-12-06 · **Status:** Accepted (renames the agents of ADR-009; behaviour unchanged)

**Decision.** The three agents are renamed so the name says what each one does:

| Before | After | Output type | Dimension key |
|---|---|---|---|
| coverage agent | **Policy Coverage Agent**: is the loss covered by the policy wording? | `PolicyCoverageJudgment` | `policy_coverage` |
| consistency / fraud agent | **Fraud & Consistency Agent**: do the documents agree; are there fraud signals? | `FraudConsistencyJudgment` | `fraud_consistency` |
| exposure agent | **Specialist Referral Agent**: does the claim need a specialist or more evidence first? | `SpecialistReferralJudgment` | `specialist_referral` |

Prompt files, `AgentSet` fields, the `dimension` values in `AttributedJudgment`, the exported JSON Schemas and the docs all use the new names. Earlier ADRs keep their original wording as the historical record.

**Reason.** "Exposure" and "consistency" are insurer jargon that don't say what the agent decides. A reader of the code, the API response or the audit should know an agent's job from its name alone. "Specialist Referral" also matches what the outcome does (`ESCALATE` to a specialist).

**Alternatives considered.**
- *Keep the short names and explain them in docs.* Dropped: names are read far more often than docs.
- *Name them after the brief's Figure 1 labels ("read the file", "coverage", "risk").* Dropped: "risk" is too broad. The Specialist Referral Agent doesn't judge fraud risk; the Fraud & Consistency Agent does.

**Consequence.** This is a breaking change to the `dimension` values in the decision response. It is acceptable before the first deployment (Milestone 4).

---

## ADR-019 — One class per agent, sharing a `JudgmentAgent` base
**Date:** 2026-12-06 · **Status:** Accepted (refines ADR-018; behaviour unchanged)

**Decision.** Each agent is its own class in its own module: `PolicyCoverageAgent`, `FraudConsistencyAgent`, `SpecialistReferralAgent`. They extend `JudgmentAgent`, which builds the OpenAI Agents SDK `Agent` (name, prompt, strict `output_type`, tools) and runs it with a timeout, returning a labelled `JudgmentOutcome` on any failure. `build_agent_set()` creates one instance of each per decision run. This replaces the single `build_agents()` function in `agents/definitions.py`.

**Reason.** A reader looking for "the agent that decides coverage" finds a class with that name, its own docstring and its own file. Adding or changing an agent touches one module. The run-and-fallback logic exists once, in the base class, instead of in the runner.

**Alternatives considered.**
- *Subclass the SDK's `Agent` dataclass directly.* Dropped: it couples our classes to SDK internals such as `clone()` and dataclass fields. Composition (`self.sdk_agent`) keeps the SDK behind one attribute.

---

## ADR-020 — Model verdicts, deterministic rules and fallbacks are three different types
**Date:** 2026-12-13 · **Status:** Accepted (supersedes the `outcome_source` / `fallback_reason` / `rule_clause_ids` fields of ADR-017)

**Decision.** `DecisionResponse.basis` is a discriminated union, keyed by `kind`:
- **`ModelVerdict`** requires `model_id`, `prompt_version`, `deciding_dimensions` (which agents decided it) and `citations_verified: true`.
- **`DeterministicRule`** requires the `rule` and the `rule_clause_ids` it rests on.
- **`DeterministicFallback`** requires a non-empty `fallback_reason`.

`outcome_source` is no longer a stored field. It is computed from `basis.kind`, so the label can't disagree with the type. A validator rejects a fallback whose outcome isn't `ESCALATE`, and a model verdict with no judgments. Each Policy Coverage judgment also returns `retrieved_clause_ids` next to its `clause_citations`.

**Reason.** The brief asks that a model verdict be distinguishable from deterministic fallback "rather than appearing as the same type of output". A label on one shared shape meets the letter, but types meet the intent. A client, the OpenAPI schema, or a reviewer can tell the three apart from structure alone, and each carries only the evidence that applies to it. Showing retrieved IDs next to cited IDs makes "cites what was actually retrieved" checkable by reading one response.

**Alternatives considered.**
- *Keep the `outcome_source` label.* Dropped: the label and its fields could drift apart.
- *Three separate endpoints or response classes.* Dropped: callers would need to branch before parsing. One response with a typed `basis` keeps a single contract.

**Consequence.** This is a breaking change to the response shape (`fallback_reason` and `rule_clause_ids` move into `basis`). It is acceptable before the first deployment.

---

## ADR-021 — Build and smoke-test the container on every run; push only after the gate
**Date:** 2026-12-13 · **Status:** Accepted (refines ADR-017's CI layout)

**Decision.** CI has four jobs. `image-build-smoke` runs after `test` on every pull request and push: it builds the image, starts the stack with `docker compose up --wait` (one command), and runs `scripts/smoke_test.py` (health, 401, 403 without claim data, deterministic `DENY`, labelled fallback). `image-push` needs **both** `eval-gate` and `image-build-smoke`, and runs only on `main` and tags.

**Reason.** Previously the image was built only inside the gated push job. With the gate failing closed (no API key yet), the image had never been built anywhere, so the container deliverable had no evidence. Splitting build from push evidences the container on every run without weakening the gate. Nothing reaches a registry unless the evaluation passed.

**Alternatives considered.**
- *Build only after the gate.* Dropped: it leaves the container untested whenever the gate is red, and that is exactly when you need to know it still builds.
- *Push an "unverified" tag before the gate.* Dropped: it defeats the point of the gate.

---

## ADR-022 — The data access boundary is its own service; calls carry the service AND the user
**Date:** 2026-12-17 · **Status:** Accepted (implements ADR-010)

**Decision.** `data-access` is a separate FastAPI service and container in front of the synthetic CMS/PAS/DMS. The co-pilot API never holds claim data of its own: it reaches the boundary over HTTP through `HttpClaimsRepository`, obtained **for** the requesting principal. Each call carries:
- `Authorization: Bearer <service JWT>`: minted per call, 2-minute life, audience `claimsense-data-access`, signed with a separate service secret;
- `X-User-Token: <the user's JWT>`: on behalf of the user;
- `X-Correlation-Id`.

The boundary verifies both tokens and re-checks entitlement for the actual user.

**Reason.** A boundary the co-pilot could bypass would not be a boundary. Requiring both tokens means a leaked service token reads nothing without a valid user, and a user token alone can't call the internal REST interface. Separate signing secrets stop one token type being passed off as the other.

**Alternatives considered.**
- *Trust an `X-Acting-User` header from the service* (the Milestone 2 design). Dropped: it lets a compromised co-pilot claim to be anyone.
- *Keep data access in-process.* Dropped: there would be no independently deployable or auditable boundary.

---

## ADR-023 — RBAC: role permissions plus record-level entitlement, in one module
**Date:** 2026-12-17 · **Status:** Accepted

**Decision.** `security/rbac.py` holds the full matrix: actions × roles (ADJUSTER, SUPERVISOR, a new read-only AUDITOR), plus record-level entitlement for claim-scoped actions. `CONFIRM_DECISION` is limited to the assigned adjuster. Auditors can read the audit trail and no claim content. Both services call `authorize()`; no prompt mentions permissions.

**Reason.** One table is easier to review, test and defend than checks scattered through routes. The accountable decision stays with the licensed adjuster (charter, SoW §1). An auditor role gives traceability without widening access to claims.

**Alternatives considered.**
- *Scopes only.* Dropped: scopes can't express "only claims assigned to you".
- *Let supervisors confirm.* Dropped for now: it changes who is accountable, which is a client decision, not a technical one.

---

## ADR-024 — Audit: per layer, joined by correlation ID, hash-chained, verifiable offline
**Date:** 2026-12-17 · **Status:** Accepted (extends ADR-002 and ADR-010)

**Decision.** Each service writes its own append-only JSONL audit file (`copilot-api.jsonl`, `data-access.jsonl`, with MCP calls marked `layer=mcp`). Every record carries user, caller, action, resource, result, reason and correlation ID, plus `prev_hash` and `record_hash` (SHA-256). Requests refused for a missing or invalid token are recorded as `AUTHENTICATE … DENIED`, including at the MCP endpoint, where an ASGI wrapper records them before the SDK refuses. `scripts/verify_audit.py` checks the chains and fields without running any service code.

**Reason.** "Independently traceable" means someone other than the service can check the trail and follow one request through both layers. Hash-chaining makes a silent edit or deletion detectable. Recording the unverified subject of a rejected token helps investigation without ever being used for access.

**Alternatives considered.**
- *One shared audit store.* Deferred to AWS (CloudWatch Logs / an append-only table). Separate files keep the layers independent for now.
- *Audit only granted calls.* Rejected by the brief.

---

## ADR-025 — An MCP server on the boundary, read-only, behind the same Gate
**Date:** 2026-12-17 · **Status:** Accepted

**Decision.** The boundary exposes a streamable-HTTP MCP server at `/mcp`, built with the MCP Python SDK v2. It has four read-only tools (`list_my_claims`, `get_claim`, `get_claim_policy`, `get_claim_documents`). Authentication uses the SDK's `TokenVerifier` with our user-token verification. Every tool goes through the same `Gate` as REST, so RBAC and audit are identical, and refusals return `FORBIDDEN` without data. The co-pilot's agents still do **not** get MCP or data tools (ADR-014).

**Reason.** It lets an adjuster's own assistant read their claims through the same trust boundary, rather than through a side door with its own rules. Keeping it read-only and off the agents avoids widening the attack surface the agents present to prompt injection.

**Alternatives considered.**
- *Give the agents MCP tools to fetch data themselves.* Dropped: a document-borne injection could then steer which records are fetched.
- *A separate MCP service.* Dropped: a second place to keep the RBAC in step.

---

## ADR-026 — Observability: Prometheus metrics behind a scrape token, one alarm, Grafana locally and CloudWatch on AWS
**Date:** 2026-12-24 · **Status:** Accepted

**Decision.** Both services expose `/metrics` (prometheus_client, a registry per app) with request counts and latency by service, method, **route template** and status, plus decisions by outcome and basis and agent failures by agent. The endpoint needs its own bearer token (`CLAIMSENSE_METRICS_TOKEN`, compared in constant time). Refused scrapes are audited as `AUTHENTICATE … DENIED`; successful scrapes are not, so a 5-second scrape doesn't flood the trail. Prometheus records error ratio, call volume and p95 latency, and evaluates one alarm, `ClaimSenseHighErrorRate`: the co-pilot API's 5xx ratio > 5% over 1 minute, held 30 s, and only with more than 0.05 req/s (3 requests a minute). 401 and 403 never count as errors. Grafana is provisioned from files (`ops/grafana`). On AWS, `infra/aws/observability.yaml` builds the same view and alarm on ALB metrics with SNS.

**Reason.** The brief asks for error rate, call volume and p95 with one alarm. Route templates and status codes carry no claim or user IDs, so the dashboard holds no personal data (constraint 3). A refusal is the system working; paging on it would train on-call to ignore the alarm. The minimum-traffic guard stops one failed request at night from paging.

**Alternatives considered.**
- *Leave `/metrics` open on the internal network.* Dropped: route and volume data still describe claims activity, and the boundary should not have an unauthenticated door.
- *Alarm on p95 latency.* Deferred: the decision route's latency is dominated by the model and needs a baseline from real traffic first.
- *CloudWatch only.* Dropped for local work: the alarm must be testable on a laptop and in CI (`promtool test rules`).

---

## ADR-027 — A generated 150-case suite, and a gate that requires the model
**Date:** 2026-12-24 · **Status:** Accepted (extends ADR-017)

**Decision.** EC-001..EC-020 stay hand-written. EC-021..EC-150 come from a seeded generator (`scripts/build_eval_suite.py`), one function per scenario, gold labels by ADR-003 precedence. 75 cases are adversarial (prompt injection 19, cross-record leakage 15, forced auto-decision 15, unauthorised access 11, date boundary 7, score trap 8), 60 are held out. The validator now requires ≥ 150 cases, ≥ 50 held out, ≥ 10 per adversarial family and per outcome. The gate adds two checks: **fallback rate ≤ 5%** and **prompt-injection accuracy ≥ 95%**, and reports accuracy per family.

**Reason.** "The gate passes with the model required" means a pass must be evidence about the model. Without the fallback check, a run where every agent failed could still pass on cases whose correct answer is ESCALATE or a code rule. Five of the nine injection phrasings are deliberately not caught by the code detector, so only the model can pass that floor. A generator makes the suite reviewable as code and reproducible bit for bit.

**Alternatives considered.**
- *130 more hand-written cases.* Dropped: slower to review, and inconsistent fixtures are hard to spot by eye.
- *Let the gate pass on deterministic outcomes alone when no key is set.* Rejected: that is exactly the false assurance the brief rules out.

---

## ADR-028 — Incident drill: a real config-drift regression, the real alarm, timed to verified recovery
**Date:** 2026-12-24 · **Status:** Accepted

**Decision.** `scripts/incident_drill.py` starts the stack with Prometheus, drives steady traffic, deploys release `0.5.1-bad` (the API ships a rotated service-token secret the boundary doesn't know, so every decision fails closed with 503), waits for the real `ClaimSenseHighErrorRate` alarm, rolls back by runbook §2, and declares recovery only when the error ratio is under 1%, the alarm has cleared and the smoke test passes. It writes a one-page report with the timeline. Two modes: `compose` (Docker, used by `make drill` and CI) and `processes` (the same services and the Prometheus binary as local processes, used where containers can't run).

**Reason.** A drill only proves something if detection uses the production alarm, not a script watching its own errors, and if "recovered" is checked rather than assumed. Configuration drift during a secret rotation is a realistic failure for this architecture, and it shows that the system fails closed.

**Alternatives considered.**
- *Break the code (raise an exception in a route).* Dropped: less realistic, and it doesn't test the boundary's behaviour.
- *Inject errors with a fault proxy.* Deferred: adds a component the client wouldn't run.

---

## ADR-029 — Releases are image tags; rollback means redeploying the previous tag
**Date:** 2026-12-24 · **Status:** Accepted

**Decision.** Compose selects the image with `CLAIMSENSE_IMAGE_TAG` (default `local`). CI pushes `sha-<commit>` tags only after the gate and smoke test pass (ADR-021). Rolling back means redeploying the last good tag with `--no-deps --force-recreate api` (ECS: the previous task definition revision). The policy corpus has its own rollback (`scripts/update_corpus.py --install` keeps `.previous.json`).

**Reason.** An immutable tag per release makes "the previous version" unambiguous and makes rollback a single, rehearsed command with no rebuild. Recreating only the API keeps the boundary and its audit trail running.

**Alternatives considered.**
- *Roll back by reverting the commit and rebuilding.* Dropped: slower, and the rebuilt image is not the one that was tested.
- *Blue/green on day one.* Deferred to the AWS deployment (ALB target groups).

---

## ADR-030 — A demo console over the running stack, with development sign-in, kept out of the services
**Date:** 2026-12-29 · **Status:** Accepted

**Decision.** A separate small web app (`src/claimsense/demo_ui`, `make ui`, compose profile `demo`) serves one page and forwards its calls to the real co-pilot API and data access boundary. The presenter picks a persona from the dataset's `users.json`; the console mints a five-minute development user token for it server-side, so the token never reaches the browser. It forwards only the four API routes the page needs. It reads the claim file through the boundary under the persona's RBAC, and reads metrics with the scrape token. It refuses to start when the JWT secret isn't the development default, unless `CLAIMSENSE_DEMO_UI=1` is set; it binds to 127.0.0.1 by default. The page is static HTML, CSS and JavaScript with no build step and no CDN, so it works offline in a meeting room, and it escapes all service text.

**Reason.** The team needs to see the system, not a terminal transcript: refusals, citations, code rules and the audit trail are the points that matter. Building the UI on the real services means the demo can't drift from what the system does. Keeping it outside the API keeps the production surface unchanged: the API's route-coverage tests still pass untouched, and there is no sign-in shortcut in any deployed service.

**Alternatives considered.**
- *Serve the page from the API with a `/demo/token` route.* Rejected: it would put a sign-in bypass in the production image.
- *A hosted mock-up with canned data.* Rejected: it shows what we say the system does, not what it does.
- *A React/Vite app.* Deferred: a build step and a dependency tree for a demo tool.

---

## ADR-031 — Accept the client's export formats natively; liability-only cover becomes a code rule
**Date:** 2026-12-29 · **Status:** Accepted (widens the contracts of ADR-009)

**Decision.** The client supplied made-up test data in their own export shape (three CSVs, `data/client_sample`). The contracts now accept it as written, alongside the generated set:
- **Identifiers:** claim IDs like `CLM-2024-1800`, policy IDs like `POL-TXA-88000`, user names like `alice`, and standard 17-character VINs.
- **New loss type and document types:** `ANIMAL`, plus the DMS's own document type names.
- **Optional claim fields:** incident type, the claimant's incident and damage descriptions, police report filed, past status, and a 12-month prior-claims count.
- **Policy cover:** which sections of cover were bought, with deductibles that may be absent for a section not bought.

`src/claimsense/data/client_csv.py` reads the CSVs. Every mapping is a direct column read, a unit conversion or a fixed table; an unknown incident type, status or reference stops the load, and every assumption is listed. A new fact, `cover_section_purchased`, and a new composer rule placed straight after the lapsed-policy rule deny an own-damage claim whose section isn't on the schedule, citing PM-2.1 or PM-2.2. No model is called. The past status (`historical_status`) is never shown to the agents and never feeds the decision. It is used for three things: hand-labelled evaluation cases (EC-151 to EC-167), a claim-by-claim backtest (`scripts/backtest_client_sample.py`), and context in the demo console. The claimant's descriptions go to the agents as untrusted text and pass through the injection detector.

**Reason.** The owner asked for the contracts to take the client's formats rather than a conversion layer, so their IDs appear unchanged everywhere: queue, decisions, audit trail and reports. Coverage is a deterministic fact (constraint 1), so a liability-only policy must be decided in code, not left to an agent to notice. Showing the past status to the agents would anchor them on the old decision; keeping it out makes the backtest a real comparison.

**Consequences.**
- The backtest's first findings, decided in code before any model call: two claims marked Approved were on policies that had ended before the loss (CLM-2024-2530, -2822), and four own-damage claims are on liability-only policies.
- The client's documents carry no text, so referrals to SIU (which need quotable conflicting evidence, SC-4) are unlikely on this data. Claims under investigation are labelled ESCALATE, with APPROVE forbidden, and the rationale says so.
- The no-cover rule takes precedence over the injury referral, as the lapsed-policy rule already did. An injury on a liability-only policy belongs to a liability claim, outside this co-pilot's scope. The Claims QA Lead should confirm this reading of PM-6.1.
- The wording has no explicit "sections shown in the schedule" clause; the rule cites the section clause itself. Proposed for the next wording version (runbook §4).

**Alternatives considered.**
- *An import adapter converting to the old shapes.* Offered; the owner chose native formats.
- *Use the past status as gold labels as is.* Rejected where the wording overrules it (approvals on lapsed policies).

---

## ADR-032 — AWS deployment: three Fargate services behind CloudFront, audit trails on EFS
**Date:** 2026-12-29 · **Status:** Accepted (implements ADR-007)

**Decision.** `infra/aws/claimsense.yaml` deploys the data access boundary, the co-pilot API and the console as three ECS Fargate services from one image. They find each other through Cloud Map (`*.claimsense.local`).
- **Routing.** An Application Load Balancer routes `/claims`, `/audit` and `/docs` to the API, `/mcp` to the boundary, and the page to the console. `/metrics` is refused at the edge, and so is everything else.
- **CloudFront** sits in front, giving HTTPS on its own `*.cloudfront.net` name without a domain. It adds a secret header, and the load balancer refuses requests without it.
- **Audit trails** go to encrypted EFS with backups, through an access point owned by the image's non-root user.
- **Secrets** (service token, metrics token, OpenAI key) live in Secrets Manager; the first two are generated at deploy time.
- **Releases** are immutable `sha-<commit>` tags in ECR (`infra/aws/registry.yaml`). `scripts/aws/deploy.sh` builds, pushes and deploys; with `IMAGE_TAG` it rolls back without rebuilding. ECS deployment circuit breakers roll back a release that never becomes healthy.
- **Observability.** The existing CloudWatch dashboard and alarm (ADR-026) are deployed against this load balancer.
- **Network.** Tasks run in public subnets with public IPs and no NAT gateway; security groups admit only the load balancer and each other.

**Reason.** The acceptance criteria ask for a deployed system that a first-time user can use from its documentation. That needs HTTPS (Cognito's hosted sign-in requires HTTPS callback addresses), durable audit trails (container disks are wiped on restart) and a one-command, rehearsable deploy and rollback. CloudFront gives HTTPS without buying a domain. One task per service keeps the single-writer audit files and the console's in-memory sessions correct.

**Alternatives considered.**
- *Private subnets with a NAT gateway.* Deferred: a fixed monthly cost for a capstone deployment; the security groups give the isolation that matters here.
- *ACM certificate on the load balancer.* Needs a domain the client doesn't have yet; CloudFront covers it.
- *Audit trail in CloudWatch Logs.* Loses the hash-chain file that `verify_audit.py` checks; EFS keeps the same format as local.
- *App Runner.* Simpler, but no EFS and less control over routing; ECS was the architecture's choice (ADR-007).

---

## ADR-033 — Real sign-in: Cognito hosted page, access tokens verified in code, roles from groups
**Date:** 2026-12-29 · **Status:** Accepted (implements ADR-016)

**Decision.**
- **Services.** With `CLAIMSENSE_AUTH_MODE=cognito`, the services accept only RS256 **access** tokens from the configured user pool. Each token is checked against the pool's published keys (fetched once and cached) for issuer, expiry, `token_use=access` and the app client it was issued to.
- **Role and regions** come from the user's Cognito groups: exactly one `role-<ROLE>` group and any number of `region-<REGION>` groups. The user ID is the Cognito username.
- **Development tokens** (HS256) stay for local runs, tests and CI. Each mode accepts only its own algorithm, so one kind of token can never pass as the other.
- **The console** in cognito mode sends users to Cognito's hosted page using the authorization code flow with PKCE. It exchanges the code server-side, verifies the token exactly as the services do, and keeps it in a server-side session. The browser holds only an HttpOnly, Secure, SameSite=Lax cookie, and requests that change something must carry a custom header.
- **Users** are created by an administrator only (`scripts/aws/create_users.py`): a one-time temporary password, changed at first sign-in. There is no self sign-up.
- **Locally**, the persona dropdown stays.

**Reason.** Criterion 2 on a deployed system means real users signing in, not a dropdown that skips sign-in. Cognito hosts the sign-in page, password rules, temporary passwords and lockout, so the codebase stores no passwords. Access tokens, not ID tokens, are what an API should accept. Groups are carried in access tokens, so no extra Lambda is needed to put the role in the token. Keeping the token server-side means page scripts can never read it.

**Consequences.**
- Switching user in a demo means signing out and in; the tour says who each step needs.
- The console's sessions are in memory, so it runs as one task and a restart signs people out.
- MFA is off for the demo pool. Turn it on before real users.
