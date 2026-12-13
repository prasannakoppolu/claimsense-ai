# Milestone 3 — Production agents

A working pipeline under change control. Every change is made on a branch and merged by pull request after CI.

## Deliverables

| # | Brief requirement | Where it is | Evidence |
|---|---|---|---|
| 1 | Agent set on the OpenAI Agents SDK with strict typed outputs | `src/claimsense/agents/`: `PolicyCoverageAgent`, `FraudConsistencyAgent`, `SpecialistReferralAgent`, all extending `JudgmentAgent`; prompts in `agents/prompts/*.md` | `tests/test_agents.py`: each agent's `output_type` is a strict JSON schema; only the Policy Coverage Agent has a tool |
| 2 | Container build and local orchestration; one command starts the stack | `Dockerfile` (multi-stage, non-root, healthcheck), `docker-compose.yml`, `scripts/smoke_test.py` | CI job `image-build-smoke` on **every** run: builds the image, starts the stack with `docker compose up --wait`, and runs 5 smoke checks over HTTP |
| 3 | Retrieval over the policy corpus; coverage cites the clause IDs actually retrieved | `src/claimsense/retrieval/` (BM25 + per-run `RetrievalLog`), `pipeline/verify.py`. Each Policy Coverage judgment in the response shows `retrieved_clause_ids` next to `clause_citations` | `tests/test_retrieval_and_verify.py`, `test_pipeline.py::test_fabricated_clause_citation_is_caught`, `test_cited_clauses_are_always_a_subset_of_retrieved_clauses` |
| 4 | CI where a failing evaluation gate blocks the image push | `.github/workflows/ci.yml`: `image-push` needs **both** `eval-gate` and `image-build-smoke` | The gate exits non-zero on a threshold miss **or** a missing API key. On `main` it has failed closed every run so far (no key yet), and `image-push` has been skipped every time |
| 5 | All four outcomes produced correctly; model verdicts distinguishable from deterministic fallback | `pipeline/compose.py` (ordered precedence rules). `DecisionResponse.basis` is one of **three different types**: `ModelVerdict`, `DeterministicRule`, `DeterministicFallback` (ADR-020) | `test_pipeline.py::test_all_four_outcomes_and_refusal_are_produced`, `test_model_verdict_rule_and_fallback_are_different_types`; OpenAPI shows the discriminated union |

## How the build maps to Figure 1 of the brief

Figure 1 divides responsibility into deterministic code, model judgment, a first decision and a licensed adjuster. Here is the same figure with the module that implements each part.

```mermaid
flowchart LR
    C["<b>Claim</b><br/>documents · policy · history<br/><i>data/repository.py</i><br/>(CMS · PAS · DMS contracts)"]
    D["<b>Deterministic code</b><br/>identity <i>api/auth.py</i><br/>access control <i>domain/entitlement.py</i><br/>policy dates · money <i>domain/facts.py</i>"]
    M["<b>Model judgment</b> (OpenAI Agents SDK)<br/>read the file <i>agents/context.py</i><br/>coverage <i>PolicyCoverageAgent</i><br/>risk <i>FraudConsistencyAgent · SpecialistReferralAgent</i>"]
    V["<b>Evidence check</b> (code)<br/><i>pipeline/verify.py</i><br/>clauses ⊆ retrieved · quotes ⊆ documents"]
    F["<b>First decision</b><br/>reasoning · citations<br/><i>pipeline/compose.py</i><br/>basis: ModelVerdict | DeterministicRule | DeterministicFallback"]
    A["<b>Licensed adjuster</b><br/>confirms every outcome<br/>DRAFT_PENDING_ADJUSTER<br/>requires_adjuster_confirmation = true"]
    S["<b>Synthetic data only</b>: every record has synthetic = true; contracts reject unknown fields"]
    C --> D
    C --> M
    M -- "every judgment states the evidence it relied on" --> V
    D --> F
    V --> F
    F --> A
    classDef code fill:#e8eef8,stroke:#1a5fb4,color:#0b2545
    classDef model fill:#fdf0e1,stroke:#c25e00,color:#4a2400
    classDef human fill:#e6f2ea,stroke:#2e7d4f,color:#123
    class D,V,F code
    class M model
    class A human
    style S fill:#fff,stroke:#888,stroke-dasharray:4 3
```

| Figure 1 box | Implemented by | Notes |
|---|---|---|
| Claim: documents, policy, history | `data/repository.py` over the typed CMS/PAS/DMS contracts | "History" is the claim's `prior_claims_36m` and `legacy_fraud_score`, shown to the agents as context, never as a rule (ADR-006) |
| Deterministic code: identity, access control | `api/auth.py` (JWT), `domain/entitlement.py` | Runs before any agent exists; refusals are audited |
| Deterministic code: policy dates, money | `domain/facts.py` | In-force check, deductible, net payable, total loss, authority limit; `Decimal`, never float |
| Model judgment: read the file | `agents/context.py` | Only this claim's file; documents fenced as untrusted; the user's typed message is never included |
| Model judgment: coverage | `PolicyCoverageAgent` | Cites only clause IDs that its search returned in this run |
| Model judgment: risk | `FraudConsistencyAgent` (fraud risk), `SpecialistReferralAgent` (injury, total-loss and evidence risk) | Each cites exact excerpts |
| Model judgment: draft decision | Each agent drafts its own verdict and reasoning; the composer assembles them | See "One deliberate difference" below |
| "Every judgment states the evidence it relied on" | `EvidenceCitation` on every judgment, checked by `pipeline/verify.py` | A judgment whose evidence fails the check cannot decide the outcome |
| First decision: reasoning, citations | `pipeline/compose.py`, `DecisionResponse` | `basis` says which kind of decision it is; `judgments` carry the citations |
| Licensed adjuster confirms every outcome | `status = DRAFT_PENDING_ADJUSTER`, `requires_adjuster_confirmation: Literal[True]` | The co-pilot can never finalise or pay (ADR-004) |
| Synthetic data only | `synthetic: Literal[True]` on every record | Unknown fields such as `ssn` fail validation |

**One deliberate difference from the figure.** Figure 1 lists "draft decision" under model judgment. Here, each agent drafts its own part (verdict, reasoning, citations), but the *outcome* is picked by ordered rules in code (ADR-009), and the summary is assembled from the agents' own words. That keeps the outcome reproducible, and it means an injected instruction or a "finalise this" request can't choose it. If a model-written narrative is wanted, a decision-drafting agent can be added after the composer. It would only phrase the outcome, never change it.

## The three agents

| Agent class (module) | Question it answers | Output | Drives |
|---|---|---|---|
| **`PolicyCoverageAgent`** (`agents/policy_coverage_agent.py`) | Is the loss covered by the policy wording, or does an exclusion or condition apply? Searches the clause corpus and cites only clauses it retrieved. | `PolicyCoverageJudgment` | `APPROVE` / `DENY` / `ESCALATE` (ambiguous wording) |
| **`FraudConsistencyAgent`** (`agents/fraud_consistency_agent.py`) | Do the documents tell the same story (time, place, people, damage, dates)? Cites the conflicting evidence. | `FraudConsistencyJudgment` | `REFER_SIU` |
| **`SpecialistReferralAgent`** (`agents/specialist_referral_agent.py`) | Does the claim need a specialist or more evidence first: injury, total loss, missing documents, ambiguous wording? | `SpecialistReferralJudgment` | `ESCALATE` |

All three extend `JudgmentAgent` (`agents/base.py`). The base builds the OpenAI Agents SDK agent with a strict output schema and runs it with a timeout, turning any failure into a labelled outcome. A subclass only declares its name, prompt and output type (plus its tools, for the Policy Coverage Agent).

None of them chooses the final outcome. The composer in code does that (`pipeline/compose.py`).

## How a decision is made

```mermaid
flowchart LR
    A["POST /claims/{id}/decision<br/>Bearer JWT"] --> B{"Entitled?<br/>(code)"}
    B -- no --> R["403 + audit DENIED<br/>no agent built"]
    B -- yes --> C["Load this claim's file<br/>(code)"]
    C --> D["Deterministic facts<br/>dates, money, thresholds,<br/>injection detector (code)"]
    D -- "policy not in force" --> X["DENY (deterministic)"]
    D --> E["3 agents in parallel (model)<br/>Policy Coverage · Fraud & Consistency<br/>· Specialist Referral"]
    E --> F["Verify citations<br/>vs retrieval log + document text (code)"]
    F --> G["Compose outcome<br/>ordered precedence rules (code)"]
    X --> H["Idempotent draft write<br/>DRAFT_PENDING_ADJUSTER"]
    G --> H
    H --> I["DecisionResponse<br/>every value source-labelled"]
```

Each response's `basis` is one of three types, and the serialised `outcome_source` label is derived from it:
| `basis.kind` | Type | `outcome_source` | Required fields | When |
|---|---|---|---|---|
| `model_verdict` | `ModelVerdict` | `model` | `model_id`, `prompt_version`, `deciding_dimensions` (which agents decided it), `citations_verified: true` | The outcome rests on verified model judgment |
| `deterministic_rule` | `DeterministicRule` | `deterministic` | `rule`, `rule_clause_ids` | A code rule decided: lapsed policy, injury, total loss, authority limit, embedded instructions |
| `deterministic_fallback` | `DeterministicFallback` | `deterministic_fallback` | `fallback_reason` (non-empty); outcome **must** be `ESCALATE` | An agent failed, timed out, or its citations failed verification |

The contract rejects inconsistent combinations, for example a fallback that approves, or a model verdict with no judgments (`tests/test_contracts.py`).

## Package layout

```
src/claimsense/
  config.py            settings from environment (thresholds, model ID, paths, auth)
  contracts/           typed contracts (Milestone 2) + rule_clause_ids, embedded_instruction_doc_ids
  domain/              deterministic logic: facts.py (dates, money, detector), entitlement.py
  data/                repository (CMS/PAS/DMS), drafts.py (idempotent writes), audit.py
  retrieval/           BM25 clause retrieval + per-run retrieval log
  agents/
    base.py                       JudgmentAgent: builds and runs an Agents SDK agent (timeout, typed output)
    policy_coverage_agent.py      PolicyCoverageAgent + its search_clauses tool
    fraud_consistency_agent.py    FraudConsistencyAgent
    specialist_referral_agent.py  SpecialistReferralAgent
    agent_set.py                  AgentSet: one instance of each, built fresh per decision run
    runner.py                     AgentsSdkProvider: runs the three in parallel
    context.py                    renders the claim file the agents read
    prompts/                      one Markdown instruction file per agent
  pipeline/            verify.py, compose.py, service.py (DecisionService)
  api/                 FastAPI app, JWT auth, ASGI entry point
  evals/               harness, scoring, gate CLI (python -m claimsense.evals)
```

## Run it

```bash
cp .env.example .env            # add OPENAI_API_KEY for model decisions
docker compose up --build       # single command; API on http://localhost:8000 (docs at /docs)

# in another shell
make token USER_ID=ADJ-101      # local dev token for a synthetic user
make decide USER_ID=ADJ-101 CLAIM=CLM-3003
make decide USER_ID=ADJ-202 CLAIM=CLM-3003   # -> 403, audited, no claim data

make smoke                      # 5 HTTP checks against the running stack
make check                      # lint + tests + eval-case validation (no network)
make eval                       # evaluation gate (needs OPENAI_API_KEY)
```

Without an API key the stack still runs. Decisions come back as `ESCALATE` / `deterministic_fallback` with the deterministic facts filled in, which shows fallback labelling in practice.

## Verified in this change

| Check | Result |
|---|---|
| `ruff check` / `ruff format --check` | clean |
| `pytest` | 149 passed (no network) |
| `scripts/validate_evals.py` | pass |
| `actionlint` / `docker compose config` | clean / valid |
| `scripts/smoke_test.py` against a live API (same uvicorn command as the image) | 5/5: healthy · 401 without token · 403 with no claim data · lapsed policy → `DENY` as `DeterministicRule` citing PM-1.2 · no model access → `ESCALATE` as `DeterministicFallback` |
| CI on `main` before this change | `test` passed; `eval-gate` failed closed (no `OPENAI_API_KEY`); image job skipped, so the push was blocked as designed |

## What is not yet evidenced, and why

- **The evaluation gate against the real model.** Neither this workspace nor the repository has an OpenAI API key, so the gate has not produced a score. It fails closed until the repository secret `OPENAI_API_KEY` is added (Settings → Secrets and variables → Actions). Until then, "all four outcomes produced correctly" is shown by the pipeline tests with scripted judgments, by the deterministic outcomes in the smoke test, and by the scorer. It is **not yet shown for model judgment**. Expect the first real run to show which prompts need tuning.
- **Local image build in the authoring workspace.** That workspace can't reach Docker Hub. The `image-build-smoke` CI job builds and runs the image on GitHub's runners on every run instead.
- **Pushing to ECR.** `image-push` pushes to GHCR. The ECR step activates once the repository variable `AWS_ROLE_ARN` (an OIDC role) is set, as part of the Milestone 4 AWS deployment.

## Tests that use scripted judgments

`tests/conftest.py::ScriptedProvider` returns fixed judgments so the pipeline can be tested without network calls. `gold_scripted_provider` derives the judgments a correct analyst would give for each eval case. It proves that the wiring and the scorer can reach every outcome and pass every case. **It is not model evidence.** The gate only ever runs `AgentsSdkProvider`.
