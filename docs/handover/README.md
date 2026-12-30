# ClaimSense AI — Handover pack

**For:** Northwind Mutual Claims Operations, IT and Security · **From:** the forward deployed engineering team · **As of:** 2026-12-24 (Milestone 5)

This page indexes everything produced during the engagement, says where each success criterion stands, and lists what Northwind must own from now on. Everything in the repository uses **synthetic data only**.

## 1. Start here

| If you want to… | Read |
|---|---|
| Understand the system in 10 minutes | [`README.md`](../../README.md), then [`docs/milestone-2/02-architecture.md`](../milestone-2/02-architecture.md) |
| Operate it | [`docs/runbook.md`](../runbook.md) (four procedures plus the alarm response) |
| Present it | [Client deck](https://claude.ai/artifact/S9rnoveiR5jt1EqH6TKaqs), [`docs/milestone-5/client-presentation.md`](../milestone-5/client-presentation.md) and the browser [demo console](../demo-console.md) |
| Test on the client's own (made-up) data | [`data/client_sample/`](../../data/client_sample/README.md) and the [backtest](../client-sample/backtest.md) |
| Change it safely | [`evals/README.md`](../../evals/README.md) (the release gate) and [`DECISIONS.md`](../../DECISIONS.md) (33 dated decisions) |
| Read the code | `src/claimsense/api/app.py` (entry point) → `pipeline/service.py` → `agents/` → `pipeline/compose.py` |

## 2. Every artefact, by milestone

### After Milestone 5 — Demo console and client sample
| Artefact | Location |
|---|---|
| Browser demo console over the running stack | [`docs/demo-console.md`](../demo-console.md), [`src/claimsense/demo_ui/`](../../src/claimsense/demo_ui/) |
| The client's CSV exports, read natively; liability-only cover as a code rule | [`data/client_sample/`](../../data/client_sample/README.md), [`src/claimsense/data/client_csv.py`](../../src/claimsense/data/client_csv.py) |
| Backtest against the client's past statuses | [`docs/client-sample/backtest.md`](../client-sample/backtest.md), [`scripts/backtest_client_sample.py`](../../scripts/backtest_client_sample.py) |
| Decisions ADR-030 and ADR-031 | [`DECISIONS.md`](../../DECISIONS.md) |

### Milestone 1 — Discovery and scoping
| Artefact | Location |
|---|---|
| Engagement charter (three systems, integration points) | [`docs/milestone-1/01-engagement-charter.md`](../milestone-1/01-engagement-charter.md) |
| Stakeholder map and RACI | [`docs/milestone-1/02-stakeholders-raci.md`](../milestone-1/02-stakeholders-raci.md) |
| Four quantified success criteria | [`docs/milestone-1/03-success-criteria.md`](../milestone-1/03-success-criteria.md) |
| Decision log ADR-001 to ADR-006 | [`DECISIONS.md`](../../DECISIONS.md) |
| First 20 evaluation cases | EC-001 to EC-020 in [`evals/cases.json`](../../evals/cases.json) |

### Milestone 2 — Statement of work, pricing and architecture
| Artefact | Location |
|---|---|
| Statement of work | [`docs/milestone-2/01-statement-of-work.md`](../milestone-2/01-statement-of-work.md) ([PDF](../milestone-2/01-statement-of-work.pdf)) |
| Architecture, data flows, code/model boundary | [`docs/milestone-2/02-architecture.md`](../milestone-2/02-architecture.md) ([diagrams](../milestone-2/img/)) |
| Pricing model (reproducible) | [`docs/milestone-2/03-pricing-model.md`](../milestone-2/03-pricing-model.md), [`scripts/pricing_model.py`](../../scripts/pricing_model.py) |
| Risk register | [`docs/milestone-2/04-risk-register.md`](../milestone-2/04-risk-register.md) (outcomes in §4 below) |
| Typed contracts for CMS, PAS, DMS | [`docs/milestone-2/05-system-contracts.md`](../milestone-2/05-system-contracts.md), [`src/claimsense/contracts/`](../../src/claimsense/contracts/), [`contracts/schemas/`](../../contracts/schemas/) |
| Synthetic data and generator | [`data/synthetic/`](../../data/synthetic/README.md), [`scripts/generate_synthetic.py`](../../scripts/generate_synthetic.py) |
| Decisions ADR-007 to ADR-012 | [`DECISIONS.md`](../../DECISIONS.md) |

### Milestone 3 — Production agents
| Artefact | Location |
|---|---|
| Three agents on the OpenAI Agents SDK | [`src/claimsense/agents/`](../../src/claimsense/agents/) |
| Retrieval and citation verification | [`src/claimsense/retrieval/`](../../src/claimsense/retrieval/), [`src/claimsense/pipeline/verify.py`](../../src/claimsense/pipeline/verify.py) |
| Outcome composition in code | [`src/claimsense/pipeline/compose.py`](../../src/claimsense/pipeline/compose.py) |
| Container, single-command stack, CI gate | [`Dockerfile`](../../Dockerfile), [`docker-compose.yml`](../../docker-compose.yml), [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) |
| Overview and evidence | [`docs/milestone-3/README.md`](../milestone-3/README.md) |
| Decisions ADR-013 to ADR-021 | [`DECISIONS.md`](../../DECISIONS.md) |

### Milestone 4 — Integration and access control
| Artefact | Location |
|---|---|
| Data access boundary service (REST + MCP) | [`src/claimsense/data_access/`](../../src/claimsense/data_access/) |
| Tokens, RBAC matrix | [`src/claimsense/security/`](../../src/claimsense/security/) |
| Hash-chained audit and offline verifier | [`src/claimsense/data/audit.py`](../../src/claimsense/data/audit.py), [`scripts/verify_audit.py`](../../scripts/verify_audit.py) |
| Recorded two-user access test | [`docs/milestone-4/evidence/two-user-test.md`](../milestone-4/evidence/two-user-test.md) |
| Overview | [`docs/milestone-4/README.md`](../milestone-4/README.md) |
| Decisions ADR-022 to ADR-025 | [`DECISIONS.md`](../../DECISIONS.md) |

### Milestone 5 — Evals, observability, reliability and handover
| Artefact | Location |
|---|---|
| 150-case suite, generator and release gate | [`evals/README.md`](../../evals/README.md), [`scripts/build_eval_suite.py`](../../scripts/build_eval_suite.py), [`src/claimsense/evals/`](../../src/claimsense/evals/) |
| Metrics, dashboard, alarm (local and AWS) | [`src/claimsense/observability/`](../../src/claimsense/observability/), [`ops/`](../../ops/), [`infra/aws/observability.yaml`](../../infra/aws/observability.yaml) |
| Incident drill and report | [`scripts/incident_drill.py`](../../scripts/incident_drill.py), [`docs/milestone-5/incident-drill/incident-report.md`](../milestone-5/incident-drill/incident-report.md) |
| Runbook and helper scripts | [`docs/runbook.md`](../runbook.md), `scripts/add_user.py`, `scripts/escalate_claim.py`, `scripts/update_corpus.py` |
| Client presentation, demo script and transcript | [`docs/milestone-5/client-presentation.md`](../milestone-5/client-presentation.md), [`scripts/demo.py`](../../scripts/demo.py), [`docs/milestone-5/demo/`](../milestone-5/demo/) |
| Overview and open items | [`docs/milestone-5/README.md`](../milestone-5/README.md) |
| Decisions ADR-026 to ADR-029 | [`DECISIONS.md`](../../DECISIONS.md) |

## 3. Success criteria: status at handover

| Criterion | Target | Status | Evidence / what closes it | Sign-off owner |
|---|---|---|---|---|
| **SC-1** Decision accuracy | ≥ 90% held-out; 100% safety-critical; 100% grounded citations | **Not yet measured.** Suite, gate and citation verifier built and tested | First gate run with `OPENAI_API_KEY` in CI (worst of 3) | Claims QA Lead |
| **SC-2** Pipeline latency | p95 ≤ 60 s granted; p95 ≤ 1 s refused | **Partly measured.** p95 is on the dashboard; refusals are answered before any agent runs | 100 decisions against the AWS deployment, read from the dashboard | IT / FDE |
| **SC-3** Adjuster confirmation | ≥ 80% unchanged; 0 unconfirmed finals | **"0 unconfirmed finals" enforced** in code (every response is `DRAFT_PENDING_ADJUSTER`; only the assigned adjuster can confirm). 80% rate not yet measured | Reviewer panel of licensed adjusters on synthetic drafts, then pilot audit trail | Claims Ops Manager |
| **SC-4** Fraud routing | Recall ≥ 90%, precision ≥ 75%; beats legacy | **Not yet measured.** Legacy rule on the suite: recall 3%, precision 20% | Same gate run as SC-1 | Head of SIU |

## 4. Risk register: outcomes at handover

| Risk | Outcome | Residual |
|---|---|---|
| R-01 Ungrounded citations | Mitigated in code: clause IDs checked against the run's retrieval log, excerpts against document text; a failure gives a labelled ESCALATE | Medium until the model's citation failure rate is measured by the gate |
| R-02 Prompt injection via documents | Mitigated: user text never reaches agents; detector for obvious phrasings; outcome and money in code; 19 injection cases with a 95% floor | Medium: subtle phrasings rely on the model, unmeasured until the key is in CI |
| R-03 Cross-record leakage or access bypass | Mitigated and evidenced: RBAC in code at both layers, route-coverage tests, recorded two-user test re-run in CI, 15 leakage cases with markers | Low |
| R-04 Latency misses SC-2 | Monitored: p95 on the dashboard per route | Medium until measured on AWS |
| R-05 Silent regression from a model, prompt or corpus change | Mitigated: pinned model and prompt, gate requires the model (fallback ≤ 5%), corpus changes go through `update_corpus.py`, error alarm and rehearsed rollback (93 s) | Low–medium |

The dated log entry for these outcomes is in the risk register.

## 5. Secrets and access inventory

Every secret is read from the environment (`src/claimsense/config.py`). Development defaults exist only so the stack starts locally; **replace every one outside a laptop**.

| Secret | Used by | Purpose | Where it should live (AWS) | Rotate |
|---|---|---|---|---|
| `OPENAI_API_KEY` | co-pilot API, eval gate | Model calls | Secrets Manager; GitHub Actions secret for CI | On staff change or 90 days |
| `CLAIMSENSE_JWT_SECRET` | both services | Verify user tokens (development only; replaced by Cognito) | Secrets Manager until Cognito | Retire at Cognito cut-over |
| `CLAIMSENSE_SERVICE_JWT_SECRET` | both services | Service-to-service token between API and boundary | **One** Secrets Manager entry read by both services (see the drill's root cause) | 90 days, both at once |
| `CLAIMSENSE_METRICS_TOKEN` | both services, Prometheus | `/metrics` scrape authentication | Secrets Manager; mounted file for Prometheus | 90 days |

| Access | Current holder | Transfer to |
|---|---|---|
| GitHub repository `prasannakoppolu/claimsense-ai` (admin) | Engagement lead | Northwind platform team (org-owned repository) |
| GitHub Actions secrets and variables (`OPENAI_API_KEY`, `CLAIMSENSE_MODEL_ID`, `AWS_ROLE_ARN`, `AWS_REGION`) | Not yet set | Northwind platform team |
| Container registry (GHCR; ECR once `AWS_ROLE_ARN` is set) | Repository | Northwind AWS account |
| AWS account, CloudWatch alarm SNS subscription | Not yet provisioned | Northwind IT; on-call email or pager |
| User directory (`data/synthetic/users.json`, synthetic) | Repository | Cognito user pool; runbook §1 until then |
| OpenAI organisation and billing | Not set up by us | Northwind procurement |

## 6. Ownership transfer checklist

- [ ] Transfer the repository to a Northwind GitHub organisation; review branch protection on `main` (PRs only, CI required).
- [ ] Add `OPENAI_API_KEY` as an Actions secret; re-run CI; record the first gate report (closes or opens SC-1 and SC-4).
- [ ] Generate production values for every secret in §5; store them in Secrets Manager; remove development defaults from deployed environments.
- [ ] Provision AWS (ECS Fargate, ALB, ECR) per ADR-007; set `AWS_ROLE_ARN`; deploy `infra/aws/observability.yaml`; subscribe on-call to the SNS topic.
- [ ] Deploy with `scripts/aws/deploy.sh` (ADR-032) and create the users with `scripts/aws/create_users.py`; Cognito replaces the development tokens there (ADR-033).
- [ ] Name an on-call owner for `ClaimSenseHighErrorRate`; run `make drill` once with them.
- [ ] Claims QA Lead confirms the injection-case labelling (REFER_SIU under PM-5.2) and owns corpus updates (runbook §4).
- [ ] Head of SIU reviews the REFER_SIU cases and signs off SC-4 after the first gate run.
- [ ] Schedule the adjuster review panel for SC-3.
- [ ] Agree data-handling terms before any real claim data is used.

## 7. Known limitations

- **No scored evaluation with the model yet.** All accuracy claims wait for the first gate run.
- **Synthetic data is cleaner than real files.** Real OCR noise, scanned photos and longer documents will lower accuracy; expect a re-baseline in the pilot.
- **Cognito sign-in is built but not yet deployed.** The services verify Cognito access tokens and the console signs in through Cognito's hosted page (ADR-033); locally, development tokens and the persona dropdown remain.
- **Local persistence.** Drafts and audit trails are files under `var/`; on AWS they move to durable storage (append-only table or CloudWatch Logs).
- **Retrieval is in-process BM25** (ADR-013). The PostgreSQL + pgvector backend from ADR-008 is behind the same interface but not built.
- **Liveness does not check the boundary.** A bad release passes its health check (drill action 2): add a readiness check before production.
- **Not deployed to AWS yet.** `scripts/aws/deploy.sh` and `infra/aws/` deploy the whole system (ADR-032), but nothing has been provisioned; the first deploy is the end-to-end test.
